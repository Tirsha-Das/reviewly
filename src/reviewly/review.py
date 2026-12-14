"""Review one pull request end to end: fetch, check budget, scan, ask the agent, format, post."""

import asyncio
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from reviewly.agents import security
from reviewly.config import Settings
from reviewly.diff import FileDiff, parse_pr_files
from reviewly.findings import Finding, rank
from reviewly.github.client import GitHubClient
from reviewly.llm import LLM, make_llm
from reviewly.paths import inside
from reviewly.static_tools import run_static_tools

log = logging.getLogger(__name__)

SEVERITY_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🟢", "info": "⚪"}


@dataclass
class Review:
    """The outcome of reviewing one PR, ready to print or post.

    head_ref and head_repo name the PR's branch and the repo it lives in (a fork's
    full name differs from the base repo); the Fixer pushes its fix PRs against them.
    """

    head_sha: str
    head_ref: str
    head_repo: str | None
    findings: list[Finding] = field(default_factory=list)
    comments: list[dict] = field(default_factory=list)  # GitHub inline review comments
    skipped_reason: str | None = None


def over_budget(files: list[dict], settings: Settings) -> str | None:
    """A polite explanation if the PR is too big to review, else None."""
    changed = sum(f.get("changes", 0) for f in files)
    if len(files) > settings.max_files:
        return (
            f"👋 Reviewly skipped this PR: it changes {len(files)} files and the limit is "
            f"{settings.max_files}. Splitting it into smaller PRs makes it easier to review."
        )
    if changed > settings.max_diff_lines:
        return (
            f"👋 Reviewly skipped this PR: it changes {changed} lines and the limit is "
            f"{settings.max_diff_lines}. Splitting it into smaller PRs makes it easier to review."
        )
    return None


def first_changed_line(finding: Finding, diffs: dict[str, FileDiff]) -> int | None:
    """The first line of the finding that this PR added, or None if it only touches old code."""
    diff = diffs.get(finding.file)
    if diff is None:
        return None
    return next(
        (n for n in sorted(diff.added_lines) if finding.line_start <= n <= finding.line_end), None
    )


def format_comment(finding: Finding) -> str:
    """Markdown for one inline comment: severity, category, title, explanation, fix."""
    icon = SEVERITY_ICON[finding.severity]
    body = (
        f"{icon} **{finding.severity.capitalize()} · `{finding.category}`: {finding.title}**\n\n"
        f"{finding.explanation}"
    )
    if finding.suggested_fix:
        body += f"\n\n**Suggested fix:** {finding.suggested_fix}"
    footer = f"Reviewly {finding.agent} agent · confidence {finding.confidence:.2f}"
    return body + f"\n\n<sub>{footer}</sub>"


def format_summary(findings: list[Finding]) -> str:
    """Markdown for the review body: counts by severity and a table of findings."""
    if not findings:
        return "🔒 **Reviewly security review:** no security issues found in the changed lines."
    counts = {s: sum(f.severity == s for f in findings) for s in SEVERITY_ICON}
    breakdown = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    noun = "finding" if len(findings) == 1 else "findings"
    rows = [
        f"| {i} | {SEVERITY_ICON[f.severity]} {f.severity.capitalize()} | "
        f"`{f.file}:{f.line_start}` | {f.title} |"
        for i, f in enumerate(findings, 1)
    ]
    return (
        f"🔒 **Reviewly security review: {len(findings)} {noun} ({breakdown})**\n\n"
        "| # | Severity | Location | Issue |\n|---|---|---|---|\n" + "\n".join(rows)
    )


async def _download(github: GitHubClient, repo: str, sha: str, diffs: list[FileDiff], root: Path):
    """Write each changed file, as of the PR head, under root so the scanners can read it."""
    contents = await asyncio.gather(
        *(github.get_file(repo, d.path, sha) for d in diffs), return_exceptions=True
    )
    for d, content in zip(diffs, contents, strict=True):
        try:
            target = inside(root, d.path)
        except ValueError:
            log.warning("Skipping unsafe path %s", d.path)
            continue
        if isinstance(content, BaseException):
            log.warning("Could not download %s: %s", d.path, content)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


async def find_issues(diffs: list[FileDiff], root: Path, llm: LLM | None) -> list[Finding]:
    """Scan the PR's files under root, ask the Security agent, keep findings on added lines.

    This is the review itself, without GitHub: the eval harness calls it on its fake PRs.
    Returns the findings ranked most severe first.
    """
    tool_findings = await asyncio.to_thread(run_static_tools, root)
    found = await security.review(diffs, tool_findings, llm)
    # Only report lines this PR added: old code isn't the author's fault.
    # shortcut: no de-duplication across tools, the Phase 5 orchestrator merges duplicates.
    by_path = {d.path: d for d in diffs}
    return [f for f in rank(found) if first_changed_line(f, by_path) is not None]


async def review_pull_request(
    github: GitHubClient, repo: str, pr_number: int, settings: Settings
) -> Review:
    """Run the whole Security review for one PR and return what to post (nothing is posted)."""
    pr = await github.get_pull_request(repo, pr_number)
    head = pr["head"]
    head_sha = head["sha"]
    # head.repo is null when the fork the PR came from was deleted.
    head_repo = (head["repo"] or {}).get("full_name")
    pinned = {"head_sha": head_sha, "head_ref": head["ref"], "head_repo": head_repo}
    files = await github.list_pr_files(repo, pr_number)
    if reason := over_budget(files, settings):
        return Review(**pinned, skipped_reason=reason)

    diffs = parse_pr_files(files)
    with tempfile.TemporaryDirectory(prefix="reviewly-") as tmp:
        await _download(github, repo, head_sha, diffs, Path(tmp))
        findings = await find_issues(diffs, Path(tmp), make_llm(settings))

    by_path = {d.path: d for d in diffs}
    review = Review(**pinned, findings=findings)
    for finding in findings:
        line = first_changed_line(finding, by_path)
        review.comments.append(
            {"path": finding.file, "line": line, "side": "RIGHT", "body": format_comment(finding)}
        )
    return review


async def post_review(github: GitHubClient, repo: str, pr_number: int, review: Review) -> None:
    """Post the skip message as a comment, or the review with its inline comments."""
    if review.skipped_reason:
        await github.post_comment(repo, pr_number, review.skipped_reason)
        return
    await github.create_review(
        repo, pr_number, review.head_sha, format_summary(review.findings), review.comments
    )

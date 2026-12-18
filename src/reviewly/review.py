"""Review one pull request end to end: fetch, check budget, load repo config, orchestrate, post."""

import asyncio
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from reviewly.config import Settings
from reviewly.diff import FileDiff, parse_pr_files
from reviewly.findings import Finding
from reviewly.github.client import GitHubClient
from reviewly.llm import make_llm
from reviewly.orchestrator import find_issues, first_changed_line, route
from reviewly.paths import inside
from reviewly.repo_config import CONFIG_FILE, RepoConfig, parse_repo_config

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
    agents: list[str] = field(default_factory=list)  # the agents the orchestrator ran
    auto_fix: bool = True  # False when the repo's .reviewly.yml turns fix PRs off
    auto_tests: bool = True  # False when the repo's .reviewly.yml turns test PRs off
    # Lines the PR added, per reviewed file; the test-coverage agent checks they are tested.
    changed: dict[str, set[int]] = field(default_factory=dict)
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


def format_summary(findings: list[Finding], agents: list[str], inline: int) -> str:
    """Markdown for the review body: which agents ran, counts by severity, and a table.

    inline is how many of the findings (the top ones) also got an inline comment.
    """
    ran = ", ".join(agents) or "none (nothing to review)"
    if not findings:
        return f"🔎 **Reviewly review:** no issues found in the changed lines.\n\nAgents: {ran}."
    counts = {s: sum(f.severity == s for f in findings) for s in SEVERITY_ICON}
    breakdown = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    noun = "finding" if len(findings) == 1 else "findings"
    rows = [
        f"| {i} | {SEVERITY_ICON[f.severity]} {f.severity.capitalize()} | {f.agent.capitalize()} | "
        f"`{f.file}:{f.line_start}` | {f.title} |"
        for i, f in enumerate(findings, 1)
    ]
    note = ""
    if inline < len(findings):
        note = f"\n\nInline comments on the top {inline}; the rest are only in this table."
    return (
        f"🔎 **Reviewly review: {len(findings)} {noun} ({breakdown})**\n\nAgents: {ran}.\n\n"
        "| # | Severity | Agent | Location | Issue |\n|---|---|---|---|---|\n"
        + "\n".join(rows)
        + note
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


async def load_repo_config(github: GitHubClient, repo: str, base_sha: str) -> RepoConfig:
    """The repo's .reviewly.yml from the PR's base commit, or defaults if it has none.

    Read from the base, not the PR head, so a PR can't turn off the review of itself.
    """
    try:
        text = await github.get_file(repo, CONFIG_FILE, base_sha)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        return RepoConfig()
    return parse_repo_config(text)


async def review_pull_request(
    github: GitHubClient, repo: str, pr_number: int, settings: Settings
) -> Review:
    """Run the whole multi-agent review for one PR and return what to post (nothing is posted)."""
    pr = await github.get_pull_request(repo, pr_number)
    head = pr["head"]
    head_sha = head["sha"]
    # head.repo is null when the fork the PR came from was deleted.
    head_repo = (head["repo"] or {}).get("full_name")
    pinned = {"head_sha": head_sha, "head_ref": head["ref"], "head_repo": head_repo}
    files = await github.list_pr_files(repo, pr_number)
    if reason := over_budget(files, settings):
        return Review(**pinned, skipped_reason=reason)

    config = await load_repo_config(github, repo, pr["base"]["sha"])
    diffs = [d for d in parse_pr_files(files) if not config.ignored(d.path)]
    with tempfile.TemporaryDirectory(prefix="reviewly-") as tmp:
        await _download(github, repo, head_sha, diffs, Path(tmp))
        findings = await find_issues(diffs, Path(tmp), make_llm(settings), config)

    by_path = {d.path: d for d in diffs}
    agents = sorted(route(diffs, config).files)
    review = Review(
        **pinned,
        findings=findings,
        agents=agents,
        auto_fix=config.auto_fix,
        auto_tests=config.auto_tests,
        changed={d.path: d.added_lines for d in diffs},
    )
    for finding in findings[: settings.max_inline_comments]:
        line = first_changed_line(finding, by_path)
        review.comments.append(
            {"path": finding.file, "line": line, "side": "RIGHT", "body": format_comment(finding)}
        )
    return review


def check_run_result(review: Review) -> tuple[str, str]:
    """(conclusion, title) of the PR's Checks entry, e.g. ("neutral", "Reviewly review — 3 issues").

    Findings give "neutral", not "failure": Reviewly informs, the team decides what blocks a merge.
    """
    if review.skipped_reason:
        return "skipped", "Reviewly skipped this PR: it is over the size limit"
    n = len(review.findings)
    if not n:
        return "success", "Reviewly review — no issues"
    return "neutral", f"Reviewly review — {n} issue{'s' if n != 1 else ''}"


async def post_review(github: GitHubClient, repo: str, pr_number: int, review: Review) -> None:
    """Post the skip message as a comment, or the review with its inline comments, then the
    check run. A 403 on the check run (the app lacks the Checks permission) is only logged."""
    if review.skipped_reason:
        summary = review.skipped_reason
        await github.post_comment(repo, pr_number, summary)
    else:
        summary = format_summary(review.findings, review.agents, len(review.comments))
        await github.create_review(repo, pr_number, review.head_sha, summary, review.comments)
    conclusion, title = check_run_result(review)
    try:
        await github.create_check_run(repo, review.head_sha, conclusion, title, summary)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 403:
            raise
        log.warning("No check run: give the GitHub App the Checks: Read & write permission")

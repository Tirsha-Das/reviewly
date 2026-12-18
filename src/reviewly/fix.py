"""After a review: let the Fixer try the top findings and open a fix PR for each verified fix."""

import asyncio
import logging
import tempfile
from pathlib import Path

import httpx

from reviewly.agents import fixer
from reviewly.agents.fixer import FixResult
from reviewly.config import Settings
from reviewly.findings import Finding
from reviewly.github import git
from reviewly.github.client import GitHubClient
from reviewly.llm import LLM, make_llm
from reviewly.review import SEVERITY_ICON, Review

log = logging.getLogger(__name__)


def format_fix_pr(result: FixResult, pr_number: int) -> tuple[str, str]:
    """Title and Markdown body of a fix PR: the finding, the test runs, and what changed."""
    f = result.finding
    assert result.baseline is not None and result.final is not None  # set on every verified fix
    title = f"Reviewly fix: {f.title} ({f.file}:{f.line_start})"
    changed = ", ".join(f"`{path}`" for path in result.changed)
    body = (
        f"🔧 **Fix for a finding on #{pr_number}**\n\n"
        f"{SEVERITY_ICON[f.severity]} **{f.severity.capitalize()} · `{f.category}`: {f.title}** "
        f"at `{f.file}:{f.line_start}`\n\n{f.explanation}\n\n"
        "### ✅ Verified in the Docker sandbox\n\n"
        "| Run | Tests |\n|---|---|\n"
        f"| Before the fix (baseline) | {result.baseline.summary} |\n"
        f"| After the fix | {result.final.summary} |\n\n"
        f"Changed: {changed}. Test runs used: {result.attempts} of {fixer.MAX_ATTEMPTS}.\n\n"
        f"<sub>Reviewly never merges its own fixes: review this, then merge it into #{pr_number}."
        "</sub>"
    )
    return title, body


def format_failure(result: FixResult) -> str:
    """The PR comment when the Fixer couldn't produce a verified fix."""
    f = result.finding
    return (
        f"🔧 Reviewly couldn't produce a verified fix for **{f.title}** "
        f"(`{f.file}:{f.line_start}`): {result.reason}."
    )


async def clone_head(review: Review, repo: str, token: str, dest: Path) -> bool:
    """Clone the PR branch into dest. False if it moved past the reviewed commit.

    A newer push gets its own review, so work on an older commit would be wasted.
    """
    # shortcut: github.com only; derive the host from GITHUB_API_URL for GitHub Enterprise.
    url = f"https://github.com/{repo}.git"
    sha = await asyncio.to_thread(git.clone, url, review.head_ref, dest, token)
    if sha != review.head_sha:
        log.info("%s moved on to %s; skipping", repo, sha)
        return False
    return True


async def open_pr(
    github: GitHubClient, repo: str, branch: str, base: str, title: str, body: str
) -> None:
    """Open a PR from branch into base. One already open for branch is fine: the push updated it."""
    try:
        url = await github.create_pull_request(repo, branch, base, title, body)
        log.info("Opened PR %s", url)
    except httpx.HTTPStatusError as exc:
        # 422: a PR from this branch is already open, and the push before this updated it.
        if exc.response.status_code != 422:
            raise
        log.info("PR from %s already open; branch updated", branch)


async def fix_one(
    github: GitHubClient,
    token: str,
    repo: str,
    pr_number: int,
    review: Review,
    finding: Finding,
    llm: LLM,
    settings: Settings,
) -> FixResult | None:
    """Clone the PR branch, run the Fixer on one finding, then open a fix PR or comment why not.

    Returns None without doing anything if the branch moved past the reviewed commit:
    the newer push gets its own review.
    """
    with tempfile.TemporaryDirectory(prefix="reviewly-fix-") as tmp:
        checkout = Path(tmp) / "repo"
        if not await clone_head(review, repo, token, checkout):
            return None
        result = await fixer.fix(finding, checkout, llm, settings.sandbox_timeout_seconds)
        if not result.fixed:
            await github.post_comment(repo, pr_number, format_failure(result))
            return result
        branch = f"reviewly/fix-{pr_number}-{finding.short_id}"
        title, body = format_fix_pr(result, pr_number)
        await asyncio.to_thread(git.commit_and_push, checkout, branch, f"fix: {title}", token)
    await open_pr(github, repo, branch, review.head_ref, title, body)
    return result


async def fix_pull_request(
    github: GitHubClient, token: str, repo: str, pr_number: int, review: Review, settings: Settings
) -> list[FixResult]:
    """Try to fix the top MAX_FIXES_PER_PR findings, one at a time, each in a fresh clone.

    Does nothing when the Fixer is off (MAX_FIXES_PER_PR=0 or auto_fix: false in the repo's
    .reviewly.yml), there is no LLM, or the review was skipped. A PR from a fork gets one
    comment: Reviewly can't push branches to forks.
    """
    findings = review.findings[: settings.max_fixes_per_pr]
    if not findings or review.skipped_reason or not review.auto_fix:
        return []
    llm = make_llm(settings)
    if llm is None:
        log.info("Fixer skipped: it needs an LLM and LLM_PROVIDER=none")
        return []
    if review.head_repo != repo:
        await github.post_comment(
            repo, pr_number, "🔧 Reviewly can't open fix PRs for pull requests from forks."
        )
        return []
    results = []
    for finding in findings:
        result = await fix_one(github, token, repo, pr_number, review, finding, llm, settings)
        if result is not None:
            results.append(result)
    return results

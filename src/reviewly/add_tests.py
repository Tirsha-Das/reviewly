"""After a review: write tests for the PR's untested changed code and open them as a PR."""

import asyncio
import logging
import tempfile
from pathlib import Path

from reviewly.agents import tester
from reviewly.agents.fixer import is_test_file
from reviewly.agents.tester import TestsResult, percent
from reviewly.config import Settings
from reviewly.fix import clone_head, open_pr
from reviewly.github import git
from reviewly.github.client import GitHubClient
from reviewly.llm import make_llm
from reviewly.review import Review

log = logging.getLogger(__name__)


def format_tests_pr(result: TestsResult, pr_number: int) -> tuple[str, str]:
    """Title and Markdown body of a test PR: what is now tested and the checks that prove it."""
    assert result.baseline is not None and result.final is not None  # set when tests are added
    title = f"Reviewly tests for #{pr_number}"
    functions = "\n".join(f"- `{t.label}`" for t in result.targets)
    files = ", ".join(f"`{path}`" for path in result.written)
    mutants = "\n".join(
        f"| `{label}` | {'✅ caught' if caught else '❌ missed'} |"
        for label, caught in result.mutants
    )
    mutation = (
        f"\n\n**Mutation check:** each function below was broken on purpose (comparisons "
        f"flipped, `+`/`-` swapped, return values replaced by `None`) and the new tests had "
        f"to fail.\n\n| Function | Mutant |\n|---|---|\n{mutants}"
        if mutants
        else ""
    )
    body = (
        f"🧪 **Tests for the untested code in #{pr_number}**\n\n"
        f"These changed functions had no test running them:\n{functions}\n\n"
        "### ✅ Verified in the Docker sandbox\n\n"
        "| Run | Tests | Coverage of the PR's changed lines |\n|---|---|---|\n"
        f"| Before (baseline) | {result.baseline.summary} | {percent(result.before)} |\n"
        f"| With the new tests | {result.final.summary} | {percent(result.after)} |"
        f"{mutation}\n\n"
        f"Added: {files}. Test runs used: {result.attempts} of {tester.MAX_ATTEMPTS}.\n\n"
        f"<sub>Reviewly never merges its own PRs: review the tests, then merge them into "
        f"#{pr_number}.</sub>"
    )
    return title, body


def format_failure(result: TestsResult) -> str:
    """The PR comment when no verified tests could be written."""
    labels = ", ".join(f"`{t.label}`" for t in result.targets)
    return f"🧪 Reviewly couldn't write verified tests for {labels}: {result.reason}."


async def add_tests_for_pr(
    github: GitHubClient, token: str, repo: str, pr_number: int, review: Review, settings: Settings
) -> TestsResult | None:
    """Write tests for the PR's untested changed Python code and open them as a PR into its branch.

    Does nothing (returns None) when the agent is off (WRITE_TESTS=false or auto_tests: false
    in the repo's .reviewly.yml), there is no LLM, the review was skipped, no non-test Python
    file changed, or the branch moved on. A fork PR gets one comment instead.
    """
    if not settings.write_tests or not review.auto_tests or review.skipped_reason:
        return None
    changed = {
        path: lines
        for path, lines in review.changed.items()
        if path.endswith(".py") and not is_test_file(path) and lines
    }
    if not changed:
        return None
    llm = make_llm(settings)
    if llm is None:
        log.info("Test agent skipped: it needs an LLM and LLM_PROVIDER=none")
        return None
    if review.head_repo != repo:
        await github.post_comment(
            repo, pr_number, "🧪 Reviewly can't open test PRs for pull requests from forks."
        )
        return None
    with tempfile.TemporaryDirectory(prefix="reviewly-tests-") as tmp:
        checkout = Path(tmp) / "repo"
        if not await clone_head(review, repo, token, checkout):
            return None
        result = await tester.add_tests(changed, checkout, llm, settings.sandbox_timeout_seconds)
        if result.nothing_to_do:
            log.info("%s#%s: every changed line is already tested", repo, pr_number)
            return result
        if not result.added:
            await github.post_comment(repo, pr_number, format_failure(result))
            return result
        branch = f"reviewly/tests-{pr_number}"
        title, body = format_tests_pr(result, pr_number)
        await asyncio.to_thread(git.commit_and_push, checkout, branch, f"test: {title}", token)
    await open_pr(github, repo, branch, review.head_ref, title, body)
    return result

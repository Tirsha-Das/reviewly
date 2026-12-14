import asyncio
import json

import httpx
import pytest

from reviewly import fix
from reviewly.agents.fixer import FixResult
from reviewly.config import get_settings
from reviewly.findings import Finding
from reviewly.github.client import GitHubClient, make_http_client
from reviewly.review import Review
from reviewly.sandbox.runner import TestRun

FINDING = Finding(
    agent="security",
    file="app.py",
    line_start=2,
    line_end=2,
    severity="critical",
    category="sql-injection",
    title="SQL injection",
    explanation="user_id goes into SQL",
    confidence=0.9,
)


def review(head_repo: str = "octo/playground") -> Review:
    return Review(head_sha="abc123", head_ref="feature", head_repo=head_repo, findings=[FINDING])


@pytest.fixture
def fixer_env(app_env, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("MAX_FIXES_PER_PR", "1")
    get_settings.cache_clear()


@pytest.fixture
def git_calls(monkeypatch):
    """Fake clone (checks out the reviewed commit) and push; records what was pushed."""
    calls: list[tuple] = []

    def clone(url, branch, dest, token):
        calls.append(("clone", url, branch, token))
        dest.mkdir()
        return "abc123"

    monkeypatch.setattr(fix.git, "clone", clone)
    monkeypatch.setattr(
        fix.git, "commit_and_push", lambda repo, branch, msg, token: calls.append(("push", branch))
    )
    return calls


def stub_fixer(monkeypatch, fixed: bool) -> None:
    async def fake(finding, repo, llm, timeout):
        run = TestRun(0, [], "3 passed in 0.1s")
        reason = "" if fixed else "the tests still fail after 3 attempts (1 failed)"
        return FixResult(finding, fixed, reason, run, run, 1, ["app.py"])

    monkeypatch.setattr(fix.fixer, "fix", fake)


def run(rev: Review) -> tuple[list[FixResult], list[tuple[str, dict]]]:
    posted: list[tuple[str, dict]] = []

    def github(request: httpx.Request) -> httpx.Response:
        posted.append((request.url.path, json.loads(request.content)))
        if request.url.path == "/repos/octo/playground/pulls":
            return httpx.Response(201, json={"html_url": "https://github.test/pull/8"})
        return httpx.Response(201, json={})

    async def go():
        async with make_http_client("https://api.github.test", httpx.MockTransport(github)) as h:
            gh = GitHubClient(h, "inst-token")
            return await fix.fix_pull_request(gh, "inst-token", "octo/playground", 7, rev,
                                              get_settings())  # fmt: skip

    return asyncio.run(go()), posted


def test_verified_fix_opens_pr_into_the_pr_branch(fixer_env, git_calls, monkeypatch) -> None:
    stub_fixer(monkeypatch, fixed=True)
    [result], posted = run(review())
    assert result.fixed
    branch = f"reviewly/fix-7-{FINDING.short_id}"
    assert git_calls == [
        ("clone", "https://github.com/octo/playground.git", "feature", "inst-token"),
        ("push", branch),
    ]
    [(path, pr)] = posted
    assert path == "/repos/octo/playground/pulls"
    assert (pr["head"], pr["base"]) == (branch, "feature")
    assert "3 passed in 0.1s" in pr["body"] and "#7" in pr["body"]


def test_failed_fix_comments_the_reason(fixer_env, git_calls, monkeypatch) -> None:
    stub_fixer(monkeypatch, fixed=False)
    _, posted = run(review())
    [(path, comment)] = posted
    assert path == "/repos/octo/playground/issues/7/comments"
    assert "couldn't produce a verified fix" in comment["body"]
    assert "still fail after 3 attempts" in comment["body"]
    assert [c[0] for c in git_calls] == ["clone"]  # nothing pushed


def test_fork_pr_gets_one_comment(fixer_env, git_calls) -> None:
    results, posted = run(review(head_repo="someone/fork"))
    assert results == [] and git_calls == []
    assert "forks" in posted[0][1]["body"]


def test_fixer_off_by_default(app_env, git_calls) -> None:
    assert run(review()) == ([], [])
    assert git_calls == []


def test_moved_branch_is_left_to_the_newer_review(fixer_env, monkeypatch) -> None:
    monkeypatch.setattr(fix.git, "clone", lambda url, branch, dest, token: "newer-sha")
    assert run(review()) == ([], [])

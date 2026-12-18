import asyncio
import json

import httpx
import pytest

from reviewly import add_tests, fix
from reviewly.agents.tester import Target, TestsResult
from reviewly.config import get_settings
from reviewly.github.client import GitHubClient, make_http_client
from reviewly.review import Review
from reviewly.sandbox.runner import TestRun

TARGET = Target("shop.py", "total", 4, 7, [6])


def review(head_repo: str = "octo/playground", changed: dict | None = None) -> Review:
    changed = {"shop.py": {4, 5, 6}, "tests/test_shop.py": {1}} if changed is None else changed
    return Review(head_sha="abc123", head_ref="feature", head_repo=head_repo, changed=changed)


@pytest.fixture
def tests_env(app_env, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("WRITE_TESTS", "true")
    get_settings.cache_clear()


@pytest.fixture
def git_calls(monkeypatch):
    """Fake clone (checks out the reviewed commit) and push; records what was pushed."""
    calls: list[tuple] = []

    def clone(url, branch, dest, token):
        calls.append(("clone", branch))
        dest.mkdir()
        return "abc123"

    monkeypatch.setattr(fix.git, "clone", clone)
    monkeypatch.setattr(
        add_tests.git,
        "commit_and_push",
        lambda repo, branch, msg, t: calls.append(("push", branch)),
    )
    return calls


def stub_tester(monkeypatch, added: bool, targets=(TARGET,)) -> list[dict]:
    """Replace the agent; record which changed files it was given."""
    seen: list[dict] = []

    async def fake(changed, repo, llm, timeout):
        seen.append(changed)
        run = TestRun(0, [], "4 passed in 0.1s")
        reason = (
            ""
            if added or not targets
            else "the tests weren't good enough after 3 runs: tests failed"
        )
        return TestsResult(
            added, reason, run, run, list(targets), before=(0, 3), after=(3, 3),
            mutants=[("shop.py:total", True)], attempts=1, written=["tests/test_new.py"],
        )  # fmt: skip

    monkeypatch.setattr(add_tests.tester, "add_tests", fake)
    return seen


def run(rev: Review) -> tuple[TestsResult | None, list[tuple[str, dict]]]:
    posted: list[tuple[str, dict]] = []

    def github(request: httpx.Request) -> httpx.Response:
        posted.append((request.url.path, json.loads(request.content)))
        if request.url.path == "/repos/octo/playground/pulls":
            return httpx.Response(201, json={"html_url": "https://github.test/pull/9"})
        return httpx.Response(201, json={})

    async def go():
        async with make_http_client("https://api.github.test", httpx.MockTransport(github)) as h:
            gh = GitHubClient(h, "inst-token")
            return await add_tests.add_tests_for_pr(gh, "inst-token", "octo/playground", 7, rev,
                                                    get_settings())  # fmt: skip

    return asyncio.run(go()), posted


def test_verified_tests_open_a_pr_into_the_pr_branch(tests_env, git_calls, monkeypatch) -> None:
    seen = stub_tester(monkeypatch, added=True)
    result, posted = run(review())
    assert result.added
    assert seen == [{"shop.py": {4, 5, 6}}]  # test files are never test targets
    assert git_calls == [("clone", "feature"), ("push", "reviewly/tests-7")]
    [(path, pr)] = posted
    assert path == "/repos/octo/playground/pulls"
    assert (pr["head"], pr["base"]) == ("reviewly/tests-7", "feature")
    body = pr["body"]
    assert "0% (0/3 lines)" in body and "100% (3/3 lines)" in body
    assert "`shop.py:total` | ✅ caught" in body


def test_unverified_tests_comment_the_reason(tests_env, git_calls, monkeypatch) -> None:
    stub_tester(monkeypatch, added=False)
    _, posted = run(review())
    [(path, comment)] = posted
    assert path == "/repos/octo/playground/issues/7/comments"
    assert "couldn't write verified tests for `shop.py:total`" in comment["body"]
    assert [c[0] for c in git_calls] == ["clone"]  # nothing pushed


def test_fully_tested_pr_gets_nothing(tests_env, git_calls, monkeypatch) -> None:
    stub_tester(monkeypatch, added=False, targets=())
    result, posted = run(review())
    assert result.nothing_to_do and posted == []


def test_off_by_default(app_env, git_calls) -> None:
    assert run(review()) == (None, [])


def test_no_python_code_changed_needs_no_clone(tests_env, git_calls) -> None:
    assert run(review(changed={"README.md": {1}, "tests/test_x.py": {2}})) == (None, [])
    assert git_calls == []


def test_fork_pr_gets_one_comment(tests_env, git_calls) -> None:
    result, posted = run(review(head_repo="someone/fork"))
    assert result is None and git_calls == []
    assert "forks" in posted[0][1]["body"]

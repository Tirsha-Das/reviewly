import asyncio
import json

import httpx
import pytest

from reviewly import handlers, orchestrator
from reviewly.config import get_settings
from reviewly.findings import Finding
from reviewly.github.client import make_http_client
from reviewly.handlers import handle_pull_request

PATCH = """@@ -1,2 +1,3 @@
 def get_user(cursor, user_id):
-    cursor.execute("SELECT * FROM users WHERE id=%s", (user_id,))
+    cursor.execute(f"SELECT * FROM users WHERE id={user_id}")
+    return cursor.fetchone()"""


def pr_payload(action: str = "opened") -> dict:
    return {
        "action": action,
        "repository": {"full_name": "octo/playground"},
        "pull_request": {"number": 7},
        "installation": {"id": 99},
    }


class FakeGitHub:
    """Pretends to be api.github.com and records what Reviewly asked for."""

    def __init__(self, file_count: int = 1, repo_config: str | None = None) -> None:
        self.file_count = file_count
        self.repo_config = repo_config  # the base branch's .reviewly.yml; None = no such file
        self.comments: list[str] = []
        self.reviews: list[dict] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/app/installations/99/access_tokens":
            return httpx.Response(201, json={"token": "inst-token"})
        if path == "/repos/octo/playground/pulls/7":
            return httpx.Response(
                200,
                json={
                    "head": {
                        "sha": "abc123",
                        "ref": "feature",
                        "repo": {"full_name": "octo/playground"},
                    },
                    "base": {"sha": "base000"},
                },
            )
        if path == "/repos/octo/playground/pulls/7/files":
            page = int(request.url.params["page"])
            start = (page - 1) * 100
            count = max(0, min(100, self.file_count - start))
            return httpx.Response(
                200,
                json=[
                    {
                        "filename": f"f{start + i}.py",
                        "status": "modified",
                        "changes": 3,
                        "patch": PATCH,
                    }
                    for i in range(count)
                ],
            )
        if path == "/repos/octo/playground/contents/.reviewly.yml":
            assert request.url.params["ref"] == "base000"  # never the PR's own copy
            if self.repo_config is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, text=self.repo_config)
        if path.startswith("/repos/octo/playground/contents/"):
            assert request.url.params["ref"] == "abc123"
            return httpx.Response(200, text="def get_user(cursor, user_id): ...\n")
        if path == "/repos/octo/playground/issues/7/comments":
            self.comments.append(json.loads(request.content)["body"])
            return httpx.Response(201, json={})
        if path == "/repos/octo/playground/pulls/7/reviews":
            self.reviews.append(json.loads(request.content))
            return httpx.Response(200, json={})
        return httpx.Response(404)


def sql_finding(line: int) -> Finding:
    return Finding(
        agent="security",
        file="f0.py",
        line_start=line,
        line_end=line,
        severity="critical",
        category="sql-injection",
        title="SQL injection",
        explanation="user_id goes into SQL",
        suggested_fix="Use a parameterized query",
        confidence=0.9,
    )


@pytest.fixture
def scanner(monkeypatch):
    """Replace the real scanners with a fixed list of findings."""
    found: list[Finding] = []
    monkeypatch.setattr(orchestrator, "run_static_tools", lambda root: list(found))
    return found


def run(payload: dict, fake: FakeGitHub) -> None:
    async def go() -> None:
        async with make_http_client("https://api.github.test", httpx.MockTransport(fake)) as http:
            await handle_pull_request(payload, http, get_settings())

    asyncio.run(go())


def test_posts_inline_comment_on_changed_line(app_env, scanner) -> None:
    scanner.append(sql_finding(2))
    fake = FakeGitHub()
    run(pr_payload(), fake)

    [posted] = fake.reviews
    assert posted["commit_id"] == "abc123"
    assert posted["event"] == "COMMENT"
    assert "1 finding (1 critical)" in posted["body"]
    assert "| Security |" in posted["body"]
    [comment] = posted["comments"]
    assert (comment["path"], comment["line"], comment["side"]) == ("f0.py", 2, "RIGHT")
    assert "SQL injection" in comment["body"]
    # The PR calls must use the installation token, not the app JWT.
    pr_calls = [r for r in fake.requests if r.url.path.startswith("/repos/")]
    assert all(r.headers["Authorization"] == "Bearer inst-token" for r in pr_calls)


def test_drops_findings_on_unchanged_lines(app_env, scanner) -> None:
    scanner.append(sql_finding(1))  # line 1 is context, not added by this PR
    fake = FakeGitHub()
    run(pr_payload("synchronize"), fake)
    [posted] = fake.reviews
    assert posted["comments"] == []
    assert "no issues found" in posted["body"]


def test_repo_config_from_base_branch_filters_findings(app_env, scanner) -> None:
    low = sql_finding(3).model_copy(update={"severity": "low", "category": "naming"})
    scanner.extend([sql_finding(2), low])
    fake = FakeGitHub(repo_config="min_severity: high\n")
    run(pr_payload(), fake)
    [posted] = fake.reviews
    assert [c["line"] for c in posted["comments"]] == [2]  # the low finding is dropped


def test_inline_comments_capped_but_table_lists_all(app_env, scanner, monkeypatch) -> None:
    monkeypatch.setenv("MAX_INLINE_COMMENTS", "1")
    get_settings.cache_clear()
    other = sql_finding(3).model_copy(update={"category": "naming", "title": "Bad name"})
    scanner.extend([sql_finding(2), other])
    fake = FakeGitHub()
    run(pr_payload(), fake)
    [posted] = fake.reviews
    assert len(posted["comments"]) == 1
    assert "Bad name" in posted["body"] and "top 1" in posted["body"]


def test_skips_oversized_pr_politely(app_env, scanner, monkeypatch) -> None:
    monkeypatch.setenv("MAX_FILES", "100")
    get_settings.cache_clear()
    fake = FakeGitHub(file_count=150)  # also checks paging past 100 files
    run(pr_payload(), fake)
    assert fake.reviews == []
    [comment] = fake.comments
    assert "changes 150 files and the limit is 100" in comment


def test_skips_pr_with_too_many_changed_lines(app_env, scanner, monkeypatch) -> None:
    monkeypatch.setenv("MAX_DIFF_LINES", "2")
    get_settings.cache_clear()
    fake = FakeGitHub()
    run(pr_payload(), fake)
    assert "changes 3 lines and the limit is 2" in fake.comments[0]


def test_ignores_closed_pr(app_env) -> None:
    fake = FakeGitHub()
    run(pr_payload("closed"), fake)
    assert fake.requests == []


def test_background_failure_is_logged_not_raised(app_env, monkeypatch, caplog) -> None:
    async def boom(*args) -> None:
        raise RuntimeError("GitHub is down")

    monkeypatch.setattr(handlers, "handle_pull_request", boom)
    asyncio.run(handlers.process_pull_request(pr_payload()))
    assert "Failed to handle pull_request event" in caplog.text

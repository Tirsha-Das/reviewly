import asyncio
import json

import httpx

from reviewly import handlers
from reviewly.github.client import make_http_client
from reviewly.handlers import handle_pull_request, hello_comment


def pr_payload(action: str = "opened") -> dict:
    return {
        "action": action,
        "repository": {"full_name": "octo/playground"},
        "pull_request": {"number": 7},
        "installation": {"id": 99},
    }


class FakeGitHub:
    """Pretends to be api.github.com and records what Reviewly asked for."""

    def __init__(self, file_count: int) -> None:
        self.file_count = file_count
        self.comments: list[str] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/app/installations/99/access_tokens":
            return httpx.Response(201, json={"token": "inst-token"})
        if path == "/repos/octo/playground/pulls/7/files":
            page = int(request.url.params["page"])
            start = (page - 1) * 100
            count = max(0, min(100, self.file_count - start))
            return httpx.Response(
                200, json=[{"filename": f"f{start + i}.py"} for i in range(count)]
            )
        if path == "/repos/octo/playground/issues/7/comments":
            self.comments.append(json.loads(request.content)["body"])
            return httpx.Response(201, json={})
        return httpx.Response(404)


def run(payload: dict, fake: FakeGitHub, private_key: str) -> None:
    async def go() -> None:
        async with make_http_client("https://api.github.test", httpx.MockTransport(fake)) as http:
            await handle_pull_request(payload, http, "12345", private_key)

    asyncio.run(go())


def test_comments_with_file_count(rsa_keys) -> None:
    fake = FakeGitHub(file_count=3)
    run(pr_payload(), fake, rsa_keys[0])
    assert fake.comments == ["👋 Reviewly saw 3 changed files."]
    # The PR calls must use the installation token, not the app JWT.
    pr_calls = [r for r in fake.requests if r.url.path.startswith("/repos/")]
    assert all(r.headers["Authorization"] == "Bearer inst-token" for r in pr_calls)


def test_counts_files_across_pages(rsa_keys) -> None:
    fake = FakeGitHub(file_count=150)
    run(pr_payload("synchronize"), fake, rsa_keys[0])
    assert fake.comments == ["👋 Reviewly saw 150 changed files."]


def test_ignores_closed_pr(rsa_keys) -> None:
    fake = FakeGitHub(file_count=3)
    run(pr_payload("closed"), fake, rsa_keys[0])
    assert fake.requests == []


def test_singular_wording() -> None:
    assert hello_comment(1) == "👋 Reviewly saw 1 changed file."


def test_background_failure_is_logged_not_raised(app_env, monkeypatch, caplog) -> None:
    async def boom(*args) -> None:
        raise RuntimeError("GitHub is down")

    monkeypatch.setattr(handlers, "handle_pull_request", boom)
    asyncio.run(handlers.process_pull_request(pr_payload()))
    assert "Failed to handle pull_request event" in caplog.text

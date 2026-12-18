import json

import pytest
from fastapi.testclient import TestClient

from reviewly import app as app_module
from reviewly.api.signature import sign
from reviewly.app import app
from reviewly.queue import job_id


def signed_headers(body: bytes, event: str, secret: str = "test-secret") -> dict:
    return {"X-GitHub-Event": event, "X-Hub-Signature-256": sign(secret, body)}


def pr_payload(action: str = "opened", sha: str = "abc123", number: int = 1) -> dict:
    return {
        "action": action,
        "repository": {"full_name": "octo/playground"},
        "pull_request": {"number": number, "head": {"sha": sha}},
        "installation": {"id": 99},
    }


@pytest.fixture
def client(app_env, redis, monkeypatch):
    """The app with fakeredis as its queue, all on one event loop (the client's portal)."""

    async def fake_pool(settings):
        return redis

    monkeypatch.setattr(app_module, "create_pool", fake_pool)
    with TestClient(app) as test_client:
        test_client.redis = redis
        yield test_client


def post_pr(client, payload: dict):
    body = json.dumps(payload).encode()
    return client.post("/webhook", content=body, headers=signed_headers(body, "pull_request"))


def queued(client) -> list[str]:
    return [j.job_id for j in client.portal.call(client.redis.queued_jobs)]


def test_health(client) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_rejects_unsigned_request(client) -> None:
    response = client.post("/webhook", content=b"{}", headers={"X-GitHub-Event": "pull_request"})
    assert response.status_code == 401
    assert queued(client) == []


def test_rejects_bad_signature(client) -> None:
    body = b'{"action": "opened"}'
    response = client.post(
        "/webhook", content=body, headers=signed_headers(body, "pull_request", "wrong")
    )
    assert response.status_code == 401


def test_answers_ping(client) -> None:
    body = b'{"zen": "hi"}'
    response = client.post("/webhook", content=body, headers=signed_headers(body, "ping"))
    assert response.json() == {"status": "pong"}


def test_ignores_other_events_and_actions(client) -> None:
    body = b"{}"
    response = client.post("/webhook", content=body, headers=signed_headers(body, "issues"))
    assert response.json()["status"] == "ignored"
    assert post_pr(client, pr_payload("closed")).json()["status"] == "ignored"
    assert queued(client) == []


def test_rejects_malformed_payload(client) -> None:
    assert post_pr(client, {"action": "opened", "pull_request": {}}).status_code == 400


def test_queues_pull_request_with_commit_job_id(client) -> None:
    response = post_pr(client, pr_payload())
    assert response.status_code == 202
    assert response.json() == {"status": "queued", "job": "review:octo/playground#1@abc123"}
    assert queued(client) == ["review:octo/playground#1@abc123"]


def test_same_commit_is_queued_once(client) -> None:
    post_pr(client, pr_payload())
    response = post_pr(client, pr_payload("reopened"))
    assert response.json()["status"] == "duplicate"
    assert len(queued(client)) == 1


def test_new_push_aborts_previous_job(client) -> None:
    post_pr(client, pr_payload(sha="old"))
    post_pr(client, pr_payload("synchronize", sha="new"))
    aborted = client.portal.call(client.redis.zrange, "arq:abort", 0, -1)
    assert aborted == [job_id("octo/playground", 1, "old").encode()]


def test_rate_limit_per_repo(client, monkeypatch) -> None:
    from reviewly.config import get_settings

    monkeypatch.setenv("MAX_REVIEWS_PER_HOUR", "2")
    get_settings.cache_clear()
    codes = [post_pr(client, pr_payload(number=n)).status_code for n in range(3)]
    assert codes == [202, 202, 429]

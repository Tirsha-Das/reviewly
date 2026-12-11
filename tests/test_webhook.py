import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from reviewly.api import app as app_module


def signed_headers(body: bytes, event: str, secret: str = "test-secret") -> dict:
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"X-GitHub-Event": event, "X-Hub-Signature-256": sig}


@pytest.fixture
def client(app_env, monkeypatch):
    calls: list[dict] = []

    async def fake_process(payload: dict) -> None:
        calls.append(payload)

    monkeypatch.setattr(app_module, "process_pull_request", fake_process)
    test_client = TestClient(app_module.app)
    test_client.calls = calls
    return test_client


def test_health(client) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_rejects_unsigned_request(client) -> None:
    response = client.post("/webhook", content=b"{}", headers={"X-GitHub-Event": "pull_request"})
    assert response.status_code == 401
    assert client.calls == []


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


def test_ignores_other_events(client) -> None:
    body = b"{}"
    response = client.post("/webhook", content=body, headers=signed_headers(body, "issues"))
    assert response.json()["status"] == "ignored"
    assert client.calls == []


def test_accepts_pull_request_and_queues_work(client) -> None:
    payload = {"action": "opened", "pull_request": {"number": 1}}
    body = json.dumps(payload).encode()
    response = client.post("/webhook", content=body, headers=signed_headers(body, "pull_request"))
    assert response.status_code == 202
    assert client.calls == [payload]

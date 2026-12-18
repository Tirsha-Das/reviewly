"""A burst of 10 PR webhooks goes through the real arq worker, on an in-memory Redis."""

import asyncio

import arq.worker
from arq.worker import Worker

from reviewly import worker
from reviewly.queue import enqueue_review


def payload(number: int) -> dict:
    return {
        "action": "opened",
        "repository": {"full_name": "octo/playground"},
        "pull_request": {"number": number, "head": {"sha": f"sha{number}"}},
        "installation": {"id": 99},
    }


def test_burst_of_ten_prs_is_reviewed_once_each(redis, monkeypatch) -> None:
    handled: list[int] = []

    async def fake_handle(p, http, settings, engine) -> None:
        await asyncio.sleep(0.01)
        handled.append(p["pull_request"]["number"])

    async def no_redis_info(*args) -> None:  # fakeredis has no INFO command
        return None

    monkeypatch.setattr(worker, "handle_pull_request", fake_handle)
    monkeypatch.setattr(arq.worker, "log_redis_info", no_redis_info)

    async def go() -> Worker:
        for n in range(10):
            await enqueue_review(redis, payload(n))
            await enqueue_review(redis, payload(n))  # each webhook delivered twice
        ctx = {"http": None, "settings": None, "db": None}
        w = Worker(
            functions=[worker.review_pr], redis_pool=redis, burst=True, poll_delay=0.01,
            handle_signals=False, allow_abort_jobs=True, ctx=ctx,
        )  # fmt: skip
        await w.async_run()
        return w

    w = asyncio.run(go())
    assert sorted(handled) == list(range(10))
    assert (w.jobs_complete, w.jobs_failed) == (10, 0)

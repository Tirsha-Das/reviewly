"""The endpoint GitHub sends webhook events to."""

import json

from fastapi import APIRouter, Header, HTTPException, Request

from reviewly.api.signature import is_valid_signature
from reviewly.config import get_settings
from reviewly.handlers import HANDLED_ACTIONS
from reviewly.queue import enqueue_review, over_rate_limit

router = APIRouter()


def pr_fields(payload: dict) -> tuple[str, str, str]:
    """(repo, PR number, head SHA) as text; raises 400 if the payload lacks them."""
    try:
        pr = payload["pull_request"]
        payload["installation"]["id"]  # the worker needs it to get a token
        return payload["repository"]["full_name"], str(pr["number"]), pr["head"]["sha"]
    except (KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Malformed pull_request payload") from exc


@router.post("/webhook", status_code=202)
async def webhook(
    request: Request,
    x_github_event: str | None = Header(default=None),
    x_hub_signature_256: str | None = Header(default=None),
) -> dict:
    """Check the signature, then queue a review for an opened, reopened or updated PR.

    Replies 202 within milliseconds; the worker does the review. 429 when the repo is over
    MAX_REVIEWS_PER_HOUR.
    """
    body = await request.body()
    settings = get_settings()
    secret = settings.github_webhook_secret.get_secret_value()
    if not is_valid_signature(secret, body, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="Invalid signature")

    if x_github_event == "ping":  # GitHub sends this once when the webhook is set up
        return {"status": "pong"}
    if x_github_event != "pull_request":
        return {"status": "ignored", "event": x_github_event}

    payload = json.loads(body)
    if payload.get("action") not in HANDLED_ACTIONS:
        return {"status": "ignored", "action": payload.get("action")}
    repo, _, _ = pr_fields(payload)
    redis = request.app.state.redis
    if await over_rate_limit(redis, repo, settings.max_reviews_per_hour):
        raise HTTPException(status_code=429, detail=f"Too many reviews for {repo} this hour")
    job = await enqueue_review(redis, payload)
    return {"status": "queued" if job else "duplicate", "job": job}

"""The endpoint GitHub sends webhook events to."""

import json

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request

from reviewly.api.signature import is_valid_signature
from reviewly.config import get_settings
from reviewly.handlers import process_pull_request

router = APIRouter()


@router.post("/webhook", status_code=202)
async def webhook(
    request: Request,
    background: BackgroundTasks,
    x_github_event: str | None = Header(default=None),
    x_hub_signature_256: str | None = Header(default=None),
) -> dict:
    body = await request.body()
    secret = get_settings().github_webhook_secret.get_secret_value()
    if not is_valid_signature(secret, body, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="Invalid signature")

    if x_github_event == "ping":  # GitHub sends this once when the webhook is set up
        return {"status": "pong"}
    if x_github_event != "pull_request":
        return {"status": "ignored", "event": x_github_event}

    payload = json.loads(body)
    # Reply to GitHub right away (it gives up after 10s), and do the work afterwards.
    background.add_task(process_pull_request, payload)
    return {"status": "accepted"}

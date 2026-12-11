"""The web server GitHub talks to.

Run locally with:  uvicorn reviewly.api.app:app --reload --port 8000
"""

import json
import logging

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from reviewly.api.signature import is_valid_signature
from reviewly.config import get_settings
from reviewly.github.client import make_http_client
from reviewly.handlers import handle_pull_request

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = FastAPI(title="Reviewly")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


async def process_pull_request(payload: dict) -> None:
    settings = get_settings()
    async with make_http_client(settings.github_api_url) as http:
        try:
            await handle_pull_request(payload, http, settings.github_app_id, settings.private_key())
        except Exception:
            log.exception("Failed to handle pull_request event")


@app.post("/webhook", status_code=202)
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

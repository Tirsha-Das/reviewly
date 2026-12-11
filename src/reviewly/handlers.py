"""What Reviewly does when a pull request event arrives."""

import logging

import httpx

from reviewly.config import get_settings
from reviewly.github.auth import create_app_jwt, get_installation_token
from reviewly.github.client import GitHubClient, make_http_client

log = logging.getLogger(__name__)

HANDLED_ACTIONS = {"opened", "synchronize", "reopened"}


def hello_comment(file_count: int) -> str:
    noun = "file" if file_count == 1 else "files"
    return f"👋 Reviewly saw {file_count} changed {noun}."


async def handle_pull_request(
    payload: dict, http: httpx.AsyncClient, app_id: str, private_key: str
) -> None:
    action = payload.get("action")
    if action not in HANDLED_ACTIONS:
        log.info("Ignoring pull_request.%s", action)
        return

    repo = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    installation_id = payload["installation"]["id"]

    app_jwt = create_app_jwt(app_id, private_key)
    token = await get_installation_token(http, app_jwt, installation_id)
    github = GitHubClient(http, token)

    files = await github.list_pr_files(repo, pr_number)
    await github.post_comment(repo, pr_number, hello_comment(len(files)))
    log.info("Commented on %s#%s (%d files)", repo, pr_number, len(files))


async def process_pull_request(payload: dict) -> None:
    """Background-task entry: runs outside the request, so log failures instead of raising."""
    settings = get_settings()
    async with make_http_client(settings.github_api_url) as http:
        try:
            await handle_pull_request(payload, http, settings.github_app_id, settings.private_key())
        except Exception:
            log.exception("Failed to handle pull_request event")

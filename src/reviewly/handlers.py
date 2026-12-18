"""What Reviewly does when a pull request event arrives."""

import logging

import httpx

from reviewly.add_tests import add_tests_for_pr
from reviewly.config import Settings, get_settings
from reviewly.fix import fix_pull_request
from reviewly.github.auth import create_app_jwt, get_installation_token
from reviewly.github.client import GitHubClient, make_http_client
from reviewly.review import post_review, review_pull_request

log = logging.getLogger(__name__)

HANDLED_ACTIONS = {"opened", "synchronize", "reopened"}


async def handle_pull_request(payload: dict, http: httpx.AsyncClient, settings: Settings) -> None:
    """Review an opened, reopened or updated PR, post it, try fixes and tests."""
    action = payload.get("action")
    if action not in HANDLED_ACTIONS:
        log.info("Ignoring pull_request.%s", action)
        return

    repo = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    installation_id = payload["installation"]["id"]

    app_jwt = create_app_jwt(settings.github_app_id, settings.private_key())
    token = await get_installation_token(http, app_jwt, installation_id)
    github = GitHubClient(http, token)

    review = await review_pull_request(github, repo, pr_number, settings)
    await post_review(github, repo, pr_number, review)
    log.info("Reviewed %s#%s: %d finding(s)", repo, pr_number, len(review.findings))
    await fix_pull_request(github, token, repo, pr_number, review, settings)
    await add_tests_for_pr(github, token, repo, pr_number, review, settings)


async def process_pull_request(payload: dict) -> None:
    """Background-task entry: runs outside the request, so log failures instead of raising."""
    settings = get_settings()
    async with make_http_client(settings.github_api_url) as http:
        try:
            await handle_pull_request(payload, http, settings)
        except Exception:
            log.exception("Failed to handle pull_request event")

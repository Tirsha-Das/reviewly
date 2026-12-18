"""What Reviewly does when a queued pull request event reaches the worker."""

import logging
import time

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from reviewly import db
from reviewly.add_tests import add_tests_for_pr
from reviewly.config import Settings
from reviewly.fix import fix_pull_request
from reviewly.github.auth import create_app_jwt, get_installation_token
from reviewly.github.client import GitHubClient
from reviewly.llm import Usage, pr_usage
from reviewly.review import post_review, review_pull_request

log = logging.getLogger(__name__)

HANDLED_ACTIONS = {"opened", "synchronize", "reopened"}


async def handle_pull_request(
    payload: dict, http: httpx.AsyncClient, settings: Settings, engine: AsyncEngine
) -> None:
    """Review an opened, reopened or updated PR, post it, try fixes and tests, save it all.

    A commit already in the database is skipped, and so is one the PR has moved past:
    the newer commit has its own job. All LLM calls share one MAX_TOKENS_PER_PR budget.
    """
    action = payload.get("action")
    if action not in HANDLED_ACTIONS:
        log.info("Ignoring pull_request.%s", action)
        return

    repo = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    sha = payload["pull_request"]["head"]["sha"]
    where = {"repo": repo, "pr": pr_number, "sha": sha}
    if await db.already_reviewed(engine, repo, pr_number, sha):
        log.info("Commit already reviewed; skipping", extra=where)
        return

    start = time.monotonic()
    usage = Usage(max_tokens=settings.max_tokens_per_pr)
    pr_usage.set(usage)
    app_jwt = create_app_jwt(settings.github_app_id, settings.private_key())
    token = await get_installation_token(http, app_jwt, payload["installation"]["id"])
    github = GitHubClient(http, token)

    review = await review_pull_request(github, repo, pr_number, settings)
    if review.head_sha != sha:
        log.info("PR moved on to %s; its own job reviews it", review.head_sha, extra=where)
        return
    await post_review(github, repo, pr_number, review)
    fixes = await fix_pull_request(github, token, repo, pr_number, review, settings)
    tests = await add_tests_for_pr(github, token, repo, pr_number, review, settings)

    attempts = [db.Attempt("fix", r.finding.title, r.fixed, r.reason) for r in fixes]
    if tests and not tests.nothing_to_do:
        target = ", ".join(t.label for t in tests.targets)
        attempts.append(db.Attempt("tests", target, tests.added, tests.reason))
    duration_ms = round((time.monotonic() - start) * 1000)
    await db.save_review(
        engine, repo, pr_number, sha, review.skipped_reason, review.findings, attempts,
        usage, duration_ms,
    )  # fmt: skip
    log.info(
        "Reviewed PR",
        extra=where | {"findings": len(review.findings), "tokens": usage.tokens,
                       "cost_usd": round(usage.cost_usd, 6), "duration_ms": duration_ms},
    )  # fmt: skip

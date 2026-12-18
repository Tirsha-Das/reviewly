"""The worker: takes review jobs off the Redis queue and runs them (arq).

Run with:  arq reviewly.worker.WorkerSettings
Up to max_jobs PRs are reviewed at once; the rest wait in Redis, so a burst of webhooks
never overloads anything.
"""

from arq.connections import RedisSettings

from reviewly import db
from reviewly.config import QueueSettings, get_settings
from reviewly.github.client import make_http_client
from reviewly.handlers import handle_pull_request
from reviewly.logs import setup_logging


async def startup(ctx: dict) -> None:
    """Once per worker: logging, settings, one shared GitHub http client, the database."""
    settings = get_settings()
    setup_logging(settings.secret_values())
    ctx["settings"] = settings
    ctx["http"] = make_http_client(settings.github_api_url)
    ctx["db"] = await db.connect(settings.database_url)


async def shutdown(ctx: dict) -> None:
    """Close what startup opened."""
    await ctx["http"].aclose()
    await ctx["db"].dispose()


async def review_pr(ctx: dict, payload: dict) -> None:
    """The job: handle one pull_request webhook payload. arq logs it if it raises."""
    await handle_pull_request(payload, ctx["http"], ctx["settings"], ctx["db"])


class WorkerSettings:
    """arq's worker configuration, read by the `arq` command."""

    functions = [review_pr]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(QueueSettings().redis_url)
    allow_abort_jobs = True  # a newer push aborts the older review (see reviewly.queue)
    max_jobs = 10  # PRs reviewed at the same time
    job_timeout = 3600  # seconds; review + fixes + tests can take a while in the sandbox
    keep_result = 3600  # a finished job id blocks a re-queue of the same commit for an hour

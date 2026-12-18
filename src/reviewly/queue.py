"""Put review jobs on the Redis queue the worker reads (arq), with per-repo rate limiting.

Idempotency starts here: the job id is the PR's commit, so a repeated webhook for the same
commit is not queued twice, and a newer commit on the same PR aborts the older job.
"""

import time

from arq.connections import ArqRedis
from arq.constants import abort_jobs_ss
from arq.utils import timestamp_ms

JOB_FUNCTION = "review_pr"  # the worker function that runs a job (reviewly.worker.review_pr)
DAY_SECONDS = 86_400


def job_id(repo: str, pr_number: int, sha: str) -> str:
    """The queue id of the review of one commit of one PR."""
    return f"review:{repo}#{pr_number}@{sha}"


async def over_rate_limit(redis: ArqRedis, repo: str, max_per_hour: int) -> bool:
    """Count one webhook for repo in the current hour; True if that goes over max_per_hour.

    0 means no limit. A fixed one-hour window: simple, and enough to stop a flood of pushes.
    """
    if not max_per_hour:
        return False
    key = f"reviewly:rate:{repo}:{int(time.time()) // 3600}"
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, 3600)
    return count > max_per_hour


async def enqueue_review(redis: ArqRedis, payload: dict) -> str | None:
    """Queue the review of the PR's head commit; abort the PR's previous job if it differs.

    Returns the job id, or None if the same commit is already queued, running or just done.
    """
    repo = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    new_id = job_id(repo, pr_number, payload["pull_request"]["head"]["sha"])
    latest = f"reviewly:latest:{repo}#{pr_number}"
    previous = await redis.set(latest, new_id, ex=DAY_SECONDS, get=True)
    if previous and previous.decode() != new_id:
        # arq's abort list: the worker cancels the job if running, or drops it before it starts.
        await redis.zadd(abort_jobs_ss, {previous.decode(): timestamp_ms()})
    job = await redis.enqueue_job(JOB_FUNCTION, payload, _job_id=new_id)
    return new_id if job else None

"""Entry point: builds the FastAPI app GitHub talks to.

Run locally with:  uvicorn reviewly.app:app --reload --port 8000
It only queues work: run the worker too (`arq reviewly.worker.WorkerSettings`), with Redis.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI

from reviewly.api.routes import health, webhook
from reviewly.config import get_settings
from reviewly.logs import setup_logging


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Set up JSON logging and the Redis queue connection for as long as the app runs."""
    settings = get_settings()
    setup_logging(settings.secret_values())
    app.state.redis = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    yield
    await app.state.redis.aclose()


app = FastAPI(title="Reviewly", lifespan=lifespan)
app.include_router(health.router)
app.include_router(webhook.router)

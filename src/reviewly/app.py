"""Entry point: builds the FastAPI app GitHub talks to.

Run locally with:  uvicorn reviewly.app:app --reload --port 8000
"""

import logging

from fastapi import FastAPI

from reviewly.api.routes import health, webhook

logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Reviewly")
app.include_router(health.router)
app.include_router(webhook.router)

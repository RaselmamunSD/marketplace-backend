"""Celery background tasks for idempotent embedding generation & reindexing.

Uses the central RabbitMQ-backed `celery_app` routed to the `embeddings` queue.
"""

import asyncio
import logging

from app.core.celery_app import celery_app
from app.core.database import get_session_factory
from app.modules.embeddings.service import (
    detect_duplicate_risk,
    embed_listing_images,
    embed_listing_text,
)

logger = logging.getLogger("aponbazar.embeddings.tasks")


async def _run_embed_text(listing_id: str, force: bool = False) -> dict:
    async with get_session_factory()() as db:
        res = await embed_listing_text(db, listing_id, force=force)
        if res.get("status") == "ready":
            await detect_duplicate_risk(db, listing_id, persist_signal=True)
        return res


async def _run_embed_images(listing_id: str, force: bool = False) -> dict:
    async with get_session_factory()() as db:
        return await embed_listing_images(db, listing_id, force=force)


@celery_app.task(
    bind=True,
    name="embeddings.embed_listing_text",
    max_retries=3,
    default_retry_delay=15,
)
def embed_listing_text_task(self, listing_id: str, force: bool = False) -> dict:
    try:
        return asyncio.run(_run_embed_text(listing_id, force=force))
    except Exception as exc:
        logger.warning("Celery embed_listing_text retry listing=%s err=%s", listing_id, exc)
        raise self.retry(exc=exc, countdown=15 * (2**self.request.retries)) from exc


@celery_app.task(
    bind=True,
    name="embeddings.embed_listing_images",
    max_retries=3,
    default_retry_delay=20,
)
def embed_listing_images_task(self, listing_id: str, force: bool = False) -> dict:
    try:
        return asyncio.run(_run_embed_images(listing_id, force=force))
    except Exception as exc:
        logger.warning("Celery embed_listing_images retry listing=%s err=%s", listing_id, exc)
        raise self.retry(exc=exc, countdown=20 * (2**self.request.retries)) from exc

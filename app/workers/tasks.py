"""Shared Celery background tasks routed through RabbitMQ queues."""

import asyncio
import logging
from typing import Any

from sqlalchemy import select

from app.core.cache import get_cache
from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.database import get_session_factory, utcnow
from app.modules.listings.models import Listing, ListingStatusHistory

logger = logging.getLogger("aponbazar.workers.tasks")


async def expire_overdue_listings_async() -> dict[str, Any]:
    """Find active listings past `expires_at` and transition them to `expired`."""
    now = utcnow()
    expired_ids: list[str] = []
    async with get_session_factory()() as db:
        rows = (
            await db.scalars(
                select(Listing).where(
                    Listing.status == "active",
                    Listing.deleted_at.is_(None),
                    Listing.expires_at.is_not(None),
                    Listing.expires_at <= now,
                )
            )
        ).all()
        for listing in rows:
            listing.status = "expired"
            db.add(
                ListingStatusHistory(
                    listing_id=listing.id,
                    from_status="active",
                    to_status="expired",
                    actor_id="system:celery-beat",
                    reason_code="AUTO_EXPIRED",
                    note="Listing exceeded configured expiration window.",
                )
            )
            expired_ids.append(listing.id)
        if expired_ids:
            await db.commit()
            prefix = f"{get_settings().cache_key_prefix}emb:"
            await get_cache().invalidate_prefix(prefix)
            # Clean search/vector indexes best-effort & notify sellers
            from app.modules.embeddings.repository import delete_embeddings_for_listing
            from app.modules.notifications.service import notify_user
            from app.modules.search.service import get_search_adapter

            adapter = get_search_adapter()
            for listing in rows:
                try:
                    await adapter.delete_document(listing.id)
                except Exception:
                    pass
                try:
                    await delete_embeddings_for_listing(db, listing.id)
                except Exception:
                    pass
                try:
                    await notify_user(
                        db,
                        user_id=listing.seller_id,
                        event_type="listing.expired",
                        title="বিজ্ঞাপনের মেয়াদ শেষ হয়েছে",
                        body=f"“{listing.title[:80]}” বিজ্ঞাপনটির মেয়াদ শেষ হয়েছে। পুনরায় চালু করতে রিনিউ করুন।",
                        link_url="/dashboard",
                        data={"listing_id": listing.id},
                    )
                except Exception:
                    pass
            await db.commit()

    return {"expired_count": len(expired_ids), "expired_ids": expired_ids}


@celery_app.task(
    bind=True,
    name="maintenance.expire_overdue_listings",
    max_retries=2,
    default_retry_delay=60,
)
def expire_overdue_listings_task(self) -> dict[str, Any]:
    try:
        return asyncio.run(expire_overdue_listings_async())
    except Exception as exc:
        logger.warning("expire_overdue_listings retry err=%s", exc)
        raise self.retry(exc=exc, countdown=60) from exc


@celery_app.task(
    bind=True,
    name="notifications.send_notification",
    max_retries=3,
    default_retry_delay=10,
)
def send_notification_task(
    self,
    *,
    channel: str,
    recipient: str,
    subject: str,
    body: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatch notification via configured channel (email | sms | push | in_app).

    External SMTP/SMS/FCM provider integrations should be plugged in via env-configured
    adapters. Never log raw secrets, OTP codes, or sensitive personal data.
    """
    try:
        logger.info(
            "Notification queued/dispatched channel=%s subject=%s meta_keys=%s",
            channel,
            subject[:80],
            sorted((metadata or {}).keys()),
        )
        return {
            "status": "dispatched",
            "channel": channel,
            "recipient_masked": recipient[:3] + "***" if len(recipient) > 3 else "***",
            "subject": subject,
        }
    except Exception as exc:
        raise self.retry(exc=exc, countdown=10 * (2**self.request.retries)) from exc


async def _dispatch_fcm_push_async(
    *,
    notification_id: str,
    user_id: str,
    title: str,
    body: str,
    link_url: str | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from app.modules.notifications.service import dispatch_fcm_for_notification

    async with get_session_factory()() as db:
        results = await dispatch_fcm_for_notification(
            db,
            notification_id=notification_id,
            user_id=user_id,
            title=title,
            body=body,
            data=data,
            link_url=link_url,
        )
    return {"notification_id": notification_id, "deliveries": results}


@celery_app.task(
    bind=True,
    name="notifications.send_fcm_push",
    max_retries=3,
    default_retry_delay=15,
)
def send_fcm_push_task(
    self,
    *,
    notification_id: str,
    user_id: str,
    title: str,
    body: str,
    link_url: str | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send Firebase Cloud Messaging HTTP v1 push notification asynchronously."""
    try:
        return asyncio.run(
            _dispatch_fcm_push_async(
                notification_id=notification_id,
                user_id=user_id,
                title=title,
                body=body,
                link_url=link_url,
                data=data,
            )
        )
    except Exception as exc:
        raise self.retry(exc=exc, countdown=15 * (2**self.request.retries)) from exc

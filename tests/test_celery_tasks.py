from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.celery_app import TASK_QUEUES, TASK_ROUTES, celery_app, enqueue_task
from app.core.database import utcnow
from app.modules.listings.models import Listing
from app.workers.tasks import expire_overdue_listings_async, send_notification_task
from tests.conftest import register_and_get_headers


def test_celery_rabbitmq_queues_routes_and_beat_schedule() -> None:
    queue_names = {q.name for q in TASK_QUEUES}
    assert queue_names == {"default", "embeddings", "notifications", "maintenance"}
    assert TASK_ROUTES["embeddings.*"]["queue"] == "embeddings"
    assert TASK_ROUTES["notifications.*"]["queue"] == "notifications"
    assert TASK_ROUTES["maintenance.*"]["queue"] == "maintenance"

    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert "expire-overdue-listings-hourly" in celery_app.conf.beat_schedule

    # Disabled broker returns False cleanly so callers degrade inline
    assert enqueue_task(send_notification_task, channel="email", recipient="a@b.com", subject="Hi", body="Test") is False


def test_send_notification_task_direct_run_masks_recipient() -> None:
    res = send_notification_task.run(
        channel="sms",
        recipient="01712345678",
        subject="Listing Approved",
        body="Your ad is live.",
        metadata={"listing_id": "abc"},
    )
    assert res["status"] == "dispatched"
    assert res["channel"] == "sms"
    assert "01712345678" not in res["recipient_masked"]


async def test_expire_overdue_listings_task_only_expires_past_due(
    client: AsyncClient, db: AsyncSession
) -> None:
    headers, _ = await register_and_get_headers(client, email="exp@example.com", phone="01777770001")
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]

    old_ad = (
        await client.post(
            "/api/v1/listings",
            headers=headers,
            json={
                "category_id": mobiles["id"],
                "title": "Overdue Phone Ad",
                "description": "This ad should be expired by Celery Beat.",
                "price_bdt": 12000,
                "condition": "used",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    fresh_ad = (
        await client.post(
            "/api/v1/listings",
            headers=headers,
            json={
                "category_id": mobiles["id"],
                "title": "Fresh Phone Ad",
                "description": "This ad should stay active.",
                "price_bdt": 15000,
                "condition": "used",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    overdue = await db.get(Listing, old_ad["id"])
    assert overdue is not None
    overdue.expires_at = utcnow() - timedelta(hours=2)
    await db.commit()

    result = await expire_overdue_listings_async()
    assert old_ad["id"] in result["expired_ids"]
    assert fresh_ad["id"] not in result["expired_ids"]

    await db.refresh(overdue)
    fresh_row = await db.get(Listing, fresh_ad["id"])
    assert overdue.status == "expired"
    assert fresh_row is not None and fresh_row.status == "active"

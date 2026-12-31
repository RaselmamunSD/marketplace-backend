"""Central Celery application configured for RabbitMQ (AMQP) broker + Redis result backend.

Queues:
  - default:       general background jobs
  - embeddings:    pgvector text/image embedding generation & duplicate checks
  - notifications: async email, SMS, and push notifications
  - maintenance:   periodic Celery Beat tasks (e.g. expiring overdue listings)

Local/CI environments without RabbitMQ fall back automatically to `memory://` broker
and `cache+memory://` backend so imports and eager unit tests work without external services.
"""

import logging
from typing import Any

from celery import Celery
from celery.schedules import crontab
from kombu import Exchange, Queue

from app.core.config import get_settings

logger = logging.getLogger("aponbazar.celery")

settings = get_settings()

_broker = settings.celery_broker_url or "memory://"
_backend = settings.celery_result_backend or settings.redis_url or "cache+memory://"

_default_exchange = Exchange("aponbazar", type="direct")

TASK_QUEUES = (
    Queue("default", _default_exchange, routing_key="default"),
    Queue("embeddings", _default_exchange, routing_key="embeddings"),
    Queue("notifications", _default_exchange, routing_key="notifications"),
    Queue("maintenance", _default_exchange, routing_key="maintenance"),
)

TASK_ROUTES = {
    "embeddings.*": {"queue": "embeddings", "routing_key": "embeddings"},
    "notifications.*": {"queue": "notifications", "routing_key": "notifications"},
    "maintenance.*": {"queue": "maintenance", "routing_key": "maintenance"},
}

celery_app = Celery(
    "aponbazar",
    broker=_broker,
    backend=_backend,
    include=[
        "app.modules.embeddings.tasks",
        "app.workers.tasks",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Dhaka",
    enable_utc=True,
    task_default_queue="default",
    task_default_exchange="aponbazar",
    task_default_routing_key="default",
    task_queues=TASK_QUEUES,
    task_routes=TASK_ROUTES,
    # Reliability for RabbitMQ workers
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_soft_time_limit=240,
    task_time_limit=300,
    result_expires=3600,
    task_always_eager=settings.celery_task_always_eager,
    beat_schedule={
        "expire-overdue-listings-hourly": {
            "task": "maintenance.expire_overdue_listings",
            "schedule": crontab(minute=0),
            "options": {"queue": "maintenance"},
        },
    },
)


def is_broker_configured() -> bool:
    s = get_settings()
    return bool(s.celery_enabled and s.celery_broker_url)


def enqueue_task(task: Any, *args: Any, **kwargs: Any) -> bool:
    """Safely publish a task to RabbitMQ when Celery is enabled.

    Returns True if published, False if broker is disabled or unreachable so callers
    can gracefully fall back to in-process async execution during MVP/dev/tests.
    """
    if not is_broker_configured():
        return False
    try:
        task.apply_async(args=args, kwargs=kwargs)
        return True
    except Exception as exc:
        logger.warning("RabbitMQ publish failed for task=%s, falling back inline: %s", task.name, exc)
        return False

import logging
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.celery_app import enqueue_task
from app.core.database import utcnow
from app.core.exceptions import NotFoundError
from app.modules.auth.models import User, UserDevice, UserProfile
from app.modules.chat.ws_manager import ws_manager
from app.modules.notifications.fcm import is_fcm_configured, send_fcm_message
from app.modules.notifications.models import Notification, NotificationDeliveryLog

logger = logging.getLogger("aponbazar.notifications.service")

DEFAULT_PREFS: dict[str, bool] = {
    "in_app": True,
    "push": True,
    "email": True,
    "sms": False,
    "price_drop_alerts": True,
    "chat_alerts": True,
}


def serialize_notification(n: Notification) -> dict[str, Any]:
    return {
        "id": n.id,
        "event_type": n.event_type,
        "title": n.title,
        "body": n.body,
        "link_url": n.link_url,
        "data": n.data or {},
        "is_read": n.is_read,
        "read_at": n.read_at.isoformat() if n.read_at else None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


def serialize_device(d: UserDevice) -> dict[str, Any]:
    token = d.fcm_token or ""
    return {
        "id": d.id,
        "platform": d.platform,
        "device_name": d.device_name,
        "token_preview": f"{token[:8]}...{token[-6:]}" if len(token) > 16 else "***",
        "has_fcm_token": bool(token),
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }


async def get_user_preferences(db: AsyncSession, user_id: str) -> dict[str, bool]:
    profile = await db.get(UserProfile, user_id)
    prefs = dict(DEFAULT_PREFS)
    if profile and isinstance(profile.notification_prefs, dict):
        prefs.update({k: bool(v) for k, v in profile.notification_prefs.items() if k in DEFAULT_PREFS})
    return prefs


async def update_user_preferences(
    db: AsyncSession, user_id: str, updates: dict[str, bool | None]
) -> dict[str, bool]:
    profile = await db.get(UserProfile, user_id)
    if profile is None:
        raise NotFoundError("PROFILE_NOT_FOUND", "User profile not found.")
    prefs = dict(DEFAULT_PREFS)
    if isinstance(profile.notification_prefs, dict):
        prefs.update({k: bool(v) for k, v in profile.notification_prefs.items() if k in DEFAULT_PREFS})
    for k, v in updates.items():
        if v is not None and k in DEFAULT_PREFS:
            prefs[k] = bool(v)
    profile.notification_prefs = prefs
    await db.commit()
    return prefs


async def register_device_token(
    db: AsyncSession,
    *,
    user_id: str,
    fcm_token: str,
    platform: str,
    device_name: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    token = fcm_token.strip()
    existing = await db.scalar(select(UserDevice).where(UserDevice.fcm_token == token))
    if existing is not None:
        existing.user_id = user_id
        existing.platform = platform
        if device_name is not None:
            existing.device_name = device_name
        if user_agent is not None:
            existing.user_agent = user_agent
        await db.commit()
        await db.refresh(existing)
        return serialize_device(existing)

    device = UserDevice(
        user_id=user_id,
        fcm_token=token,
        platform=platform,
        device_name=device_name,
        user_agent=user_agent,
    )
    db.add(device)
    await db.commit()
    await db.refresh(device)
    return serialize_device(device)


async def list_user_devices(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(UserDevice)
            .where(UserDevice.user_id == user_id, UserDevice.fcm_token.is_not(None))
            .order_by(UserDevice.updated_at.desc())
        )
    ).all()
    return [serialize_device(d) for d in rows]


async def remove_device_token(db: AsyncSession, *, user_id: str, token_or_id: str) -> dict[str, bool]:
    device = await db.scalar(
        select(UserDevice).where(
            UserDevice.user_id == user_id,
            or_(UserDevice.id == token_or_id, UserDevice.fcm_token == token_or_id),
        )
    )
    if device is None:
        raise NotFoundError("DEVICE_NOT_FOUND", "Registered device token not found.")
    await db.delete(device)
    await db.commit()
    return {"deleted": True}


async def dispatch_fcm_for_notification(
    db: AsyncSession,
    *,
    notification_id: str,
    user_id: str,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    link_url: str | None = None,
) -> list[dict[str, Any]]:
    """Send FCM push to every registered device token for `user_id`, pruning unregistered tokens."""
    devices = (
        await db.scalars(
            select(UserDevice).where(UserDevice.user_id == user_id, UserDevice.fcm_token.is_not(None))
        )
    ).all()
    results: list[dict[str, Any]] = []
    for device in devices:
        token = device.fcm_token
        if not token:
            continue
        res = await send_fcm_message(
            token=token,
            title=title,
            body=body,
            data={**(data or {}), "notification_id": notification_id},
            link_url=link_url,
        )
        log_row = NotificationDeliveryLog(
            notification_id=notification_id,
            device_id=device.id,
            channel="fcm",
            status=res.status,
            provider_message_id=res.message_id,
            error_code=res.error_code,
        )
        db.add(log_row)
        if res.status == "unregistered":
            device.fcm_token = None
        results.append(
            {
                "device_id": device.id,
                "platform": device.platform,
                "status": res.status,
                "error_code": res.error_code,
            }
        )
    if devices:
        await db.commit()
    return results


def _event_allowed_by_prefs(event_type: str, prefs: dict[str, bool], channel: str) -> bool:
    if not prefs.get(channel, True):
        return False
    if event_type.startswith(("message.", "offer.")) and not prefs.get("chat_alerts", True):
        return False
    if event_type == "price_drop" and not prefs.get("price_drop_alerts", True):
        return False
    return True


async def notify_user(
    db: AsyncSession,
    *,
    user_id: str,
    event_type: str,
    title: str,
    body: str,
    link_url: str | None = None,
    data: dict[str, Any] | None = None,
    send_push: bool = True,
) -> dict[str, Any] | None:
    """Create in-app notification, emit real-time WS event, and dispatch FCM push."""
    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None:
        return None

    prefs = await get_user_preferences(db, user_id)
    allow_in_app = _event_allowed_by_prefs(event_type, prefs, "in_app")
    allow_push = send_push and _event_allowed_by_prefs(event_type, prefs, "push")

    if not allow_in_app and not allow_push:
        return None

    notif = Notification(
        user_id=user_id,
        event_type=event_type,
        title=title[:160],
        body=body,
        link_url=link_url,
        data=data or {},
    )
    db.add(notif)
    await db.commit()
    await db.refresh(notif)

    serialized = serialize_notification(notif)

    # Real-time WebSocket push (best-effort)
    if allow_in_app:
        try:
            await ws_manager.broadcast_to_users(
                [user_id],
                {"type": "notification.new", "data": serialized},
            )
        except Exception as exc:
            logger.debug("WS notification broadcast failed: %s", exc)

    # FCM push via Celery/RabbitMQ when enabled, otherwise inline best-effort
    if allow_push:
        from app.workers.tasks import send_fcm_push_task

        queued = enqueue_task(
            send_fcm_push_task,
            notification_id=notif.id,
            user_id=user_id,
            title=notif.title,
            body=notif.body,
            link_url=notif.link_url,
            data=notif.data,
        )
        if not queued:
            await dispatch_fcm_for_notification(
                db,
                notification_id=notif.id,
                user_id=user_id,
                title=notif.title,
                body=notif.body,
                data=notif.data,
                link_url=notif.link_url,
            )

    return serialized


async def list_notifications(
    db: AsyncSession,
    *,
    user_id: str,
    unread_only: bool = False,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(Notification).where(Notification.user_id == user_id)
    count_stmt = select(func.count()).select_from(Notification).where(Notification.user_id == user_id)
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
        count_stmt = count_stmt.where(Notification.is_read.is_(False))
    total = (await db.scalar(count_stmt)) or 0
    rows = (
        await db.scalars(
            stmt.order_by(Notification.created_at.desc()).offset((page - 1) * limit).limit(limit)
        )
    ).all()
    return [serialize_notification(n) for n in rows], total


async def get_unread_count(db: AsyncSession, user_id: str) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        )
    ) or 0


async def mark_notification_read(
    db: AsyncSession, *, user_id: str, notification_id: str
) -> dict[str, Any]:
    notif = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
    )
    if notif is None:
        raise NotFoundError("NOTIFICATION_NOT_FOUND", "Notification not found.")
    if not notif.is_read:
        notif.is_read = True
        notif.read_at = utcnow()
        await db.commit()
        await db.refresh(notif)
    return serialize_notification(notif)


async def mark_all_notifications_read(db: AsyncSession, user_id: str) -> int:
    now = utcnow()
    result = await db.execute(
        update(Notification)
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        .values(is_read=True, read_at=now)
    )
    await db.commit()
    return int(result.rowcount or 0)


async def delete_notification(
    db: AsyncSession, *, user_id: str, notification_id: str
) -> dict[str, bool]:
    notif = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
    )
    if notif is None:
        raise NotFoundError("NOTIFICATION_NOT_FOUND", "Notification not found.")
    await db.delete(notif)
    await db.commit()
    return {"deleted": True}


def notification_system_status() -> dict[str, Any]:
    return {"fcm_configured": is_fcm_configured()}

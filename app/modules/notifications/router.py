from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.auth.service import user_role_codes
from app.modules.notifications.schemas import (
    AdminSendNotificationRequest,
    DeviceTokenRegisterRequest,
    NotificationPrefsUpdate,
    SelfTestNotificationRequest,
)
from app.modules.notifications.service import (
    delete_notification,
    get_unread_count,
    get_user_preferences,
    list_notifications,
    list_user_devices,
    mark_all_notifications_read,
    mark_notification_read,
    notification_system_status,
    notify_user,
    register_device_token,
    remove_device_token,
    update_user_preferences,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("")
async def get_my_notifications(
    request: Request,
    unread_only: bool = False,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items, total = await list_notifications(
        db, user_id=current_user.id, unread_only=unread_only, page=page, limit=limit
    )
    return envelope(
        items,
        request=request,
        meta={"total": total, "page": page, "limit": limit},
    )


@router.get("/unread-count")
async def my_unread_count(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    count = await get_unread_count(db, current_user.id)
    return envelope({"unread_count": count, **notification_system_status()}, request=request)


@router.post("/{notification_id}/read")
async def read_one(
    notification_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await mark_notification_read(db, user_id=current_user.id, notification_id=notification_id)
    return envelope(data, request=request)


@router.post("/read-all")
async def read_all(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    updated = await mark_all_notifications_read(db, current_user.id)
    return envelope({"marked_read": updated}, request=request)


@router.delete("/{notification_id}")
async def remove_one(
    notification_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await delete_notification(db, user_id=current_user.id, notification_id=notification_id),
        request=request,
    )


@router.get("/preferences")
async def read_preferences(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_user_preferences(db, current_user.id), request=request)


@router.patch("/preferences")
async def patch_preferences(
    payload: NotificationPrefsUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await update_user_preferences(db, current_user.id, payload.model_dump(exclude_unset=True))
    return envelope(data, request=request)


@router.get("/devices")
async def get_devices(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_user_devices(db, current_user.id), request=request)


@router.post("/devices", status_code=201)
async def register_device(
    payload: DeviceTokenRegisterRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await register_device_token(
        db,
        user_id=current_user.id,
        fcm_token=payload.fcm_token,
        platform=payload.platform,
        device_name=payload.device_name,
        user_agent=request.headers.get("user-agent"),
    )
    return envelope(data, request=request)


@router.delete("/devices/{token_or_id}")
async def unregister_device(
    token_or_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await remove_device_token(db, user_id=current_user.id, token_or_id=token_or_id),
        request=request,
    )


@router.post("/test")
async def send_self_test(
    payload: SelfTestNotificationRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    created = await notify_user(
        db,
        user_id=current_user.id,
        event_type="test",
        title=payload.title,
        body=payload.body,
        link_url=payload.link_url,
        data={"source": "self_test"},
    )
    return envelope({"notification": created, **notification_system_status()}, request=request)


@router.post("/admin/send")
async def admin_send_notification(
    payload: AdminSendNotificationRequest,
    request: Request,
    actor: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if not (set(user_role_codes(actor)) & {"admin", "super_admin"}):
        raise ForbiddenError("PERMISSION_DENIED", "Admin role required to send notifications.")
    created = await notify_user(
        db,
        user_id=payload.user_id,
        event_type=payload.event_type,
        title=payload.title,
        body=payload.body,
        link_url=payload.link_url,
        data=payload.data,
        send_push=payload.send_push,
    )
    if created is None:
        raise NotFoundError("USER_NOT_FOUND", "Target user not found or notifications disabled.")
    return envelope(created, request=request)

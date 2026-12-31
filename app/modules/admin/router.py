from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ForbiddenError
from app.core.responses import envelope
from app.modules.admin.schemas import (
    ModerationListingDecisionRequest,
    ReportResolveRequest,
    SettingUpdateRequest,
    UserRolesUpdateRequest,
    UserStatusUpdateRequest,
    UserVerifyRequest,
)
from app.modules.admin.service import (
    get_overview_stats,
    list_admin_users,
    list_audit_logs,
    list_moderation_listings,
    list_reports,
    list_settings,
    moderate_listing,
    resolve_report,
    update_setting,
    update_user_roles,
    update_user_status,
    update_user_verification,
)
from app.modules.auth.dependencies import get_current_user, require_permission
from app.modules.auth.models import User
from app.modules.auth.service import user_role_codes
from app.modules.categories.service import list_category_tree

router = APIRouter(prefix="/admin", tags=["Admin & Moderation"])

STAFF_ROLES = {
    "content_moderator",
    "customer_support",
    "finance_manager",
    "admin",
    "super_admin",
}


def require_staff(user: User = Depends(get_current_user)) -> User:
    if not (set(user_role_codes(user)) & STAFF_ROLES):
        raise ForbiddenError("STAFF_ONLY", "Admin or moderator role required.")
    return user


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("/overview")
async def admin_overview(
    request: Request,
    _staff: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_overview_stats(db), request=request)


@router.get("/users")
async def admin_users(
    request: Request,
    q: str | None = None,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    _admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items, total = await list_admin_users(db, q=q, status=status, page=page, limit=limit)
    return envelope(items, request=request, meta={"page": page, "limit": limit, "total": total})


@router.patch("/users/{user_id}/status")
async def admin_user_status(
    user_id: str,
    payload: UserStatusUpdateRequest,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await update_user_status(
        db,
        actor=admin,
        target_user_id=user_id,
        new_status=payload.status,
        note=payload.note,
        ip_address=_ip(request),
    )
    return envelope(data, request=request)


@router.post("/users/{user_id}/verify")
async def admin_user_verify(
    user_id: str,
    payload: UserVerifyRequest,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await update_user_verification(
        db,
        actor=admin,
        target_user_id=user_id,
        is_verified_seller=payload.is_verified_seller,
        is_verified_business=payload.is_verified_business,
        note=payload.note,
        ip_address=_ip(request),
    )
    return envelope(data, request=request)


@router.put("/users/{user_id}/roles")
async def admin_user_roles(
    user_id: str,
    payload: UserRolesUpdateRequest,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await update_user_roles(
        db,
        actor=admin,
        target_user_id=user_id,
        role_codes=payload.roles,
        note=payload.note,
        ip_address=_ip(request),
    )
    return envelope(data, request=request)


@router.get("/moderation/listings")
async def admin_moderation_listings(
    request: Request,
    status: str | None = None,
    q: str | None = None,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    _mod: User = Depends(require_permission("moderation:approve")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items, total = await list_moderation_listings(db, status=status, q=q, page=page, limit=limit)
    return envelope(items, request=request, meta={"page": page, "limit": limit, "total": total})


@router.post("/moderation/listings/{listing_id}/decision")
async def admin_moderate_listing(
    listing_id: str,
    payload: ModerationListingDecisionRequest,
    request: Request,
    mod: User = Depends(require_permission("moderation:approve")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await moderate_listing(
        db,
        actor=mod,
        listing_id=listing_id,
        decision=payload.decision,
        reason_code=payload.reason_code,
        note=payload.note,
        ip_address=_ip(request),
    )
    return envelope(data, request=request)


@router.get("/reports")
async def admin_reports(
    request: Request,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    _staff: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items, total = await list_reports(db, status=status, page=page, limit=limit)
    return envelope(items, request=request, meta={"page": page, "limit": limit, "total": total})


@router.post("/reports/{report_id}/resolve")
async def admin_resolve_report(
    report_id: str,
    payload: ReportResolveRequest,
    request: Request,
    mod: User = Depends(require_permission("moderation:approve")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await resolve_report(
        db,
        actor=mod,
        report_id=report_id,
        new_status=payload.status,
        note=payload.note,
        ip_address=_ip(request),
    )
    return envelope(data, request=request)


@router.get("/categories")
async def admin_categories(
    request: Request,
    _admin: User = Depends(require_permission("categories:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_category_tree(db, include_inactive=True), request=request)


@router.get("/settings")
async def admin_settings(
    request: Request,
    _admin: User = Depends(require_permission("audit:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_settings(db), request=request)


@router.patch("/settings/{key}")
async def admin_update_setting(
    key: str,
    payload: SettingUpdateRequest,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if "super_admin" not in user_role_codes(admin) and key.startswith("feature_"):
        raise ForbiddenError("PERMISSION_DENIED", "Only super_admin can toggle feature flags.")
    data = await update_setting(
        db,
        actor=admin,
        key=key,
        value=payload.value,
        description=payload.description,
        ip_address=_ip(request),
    )
    return envelope(data, request=request)


@router.get("/audit-logs")
async def admin_audit_logs(
    request: Request,
    action: str | None = None,
    resource_type: str | None = None,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=30, ge=1, le=100),
    _admin: User = Depends(require_permission("audit:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items, total = await list_audit_logs(
        db, action=action, resource_type=resource_type, page=page, limit=limit
    )
    return envelope(items, request=request, meta={"page": page, "limit": limit, "total": total})

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, NotFoundError
from app.modules.admin.models import AuditLog, SystemSetting
from app.modules.auth.models import Role, User, UserRole
from app.modules.auth.service import (
    logout_all_sessions,
    serialize_user,
    user_role_codes,
)
from app.modules.categories.models import Category
from app.modules.listings.models import Listing, ListingReport
from app.modules.listings.service import serialize_listing, transition_listing_status

DEFAULT_SETTINGS: dict[str, tuple[object, str]] = {
    "brand_name": ("AponBazar", "Platform display brand name"),
    "default_currency": ("BDT", "Default marketplace currency"),
    "default_free_ad_limit": (5, "Fallback free active ads per user/category"),
    "require_ad_pre_moderation": (False, "Require moderator approval before ads go live"),
    "feature_overseas_jobs": (False, "Regulated feature — requires BMET/legal approval"),
    "feature_secure_orders": (False, "Optional partner checkout & courier flow"),
    "feature_escrow_enabled": (False, "Disabled pending legal/licensing clearance"),
    "maintenance_mode": (False, "Temporarily disable public writes for maintenance"),
}


async def record_audit(
    db: AsyncSession,
    *,
    actor: User,
    action: str,
    resource_type: str,
    resource_id: str,
    before_state: dict | None = None,
    after_state: dict | None = None,
    note: str | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_id=actor.id,
        actor_email=actor.email or actor.phone,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        before_state=before_state,
        after_state=after_state,
        note=note,
        ip_address=ip_address,
    )
    db.add(entry)
    await db.flush()
    return entry


async def ensure_default_settings(db: AsyncSession) -> None:
    existing = {s.key for s in (await db.scalars(select(SystemSetting))).all()}
    for key, (val, desc) in DEFAULT_SETTINGS.items():
        if key not in existing:
            db.add(SystemSetting(key=key, value_json={"value": val}, description=desc))
    await db.commit()


async def get_overview_stats(db: AsyncSession) -> dict:
    total_users = (await db.scalar(select(func.count()).select_from(User).where(User.deleted_at.is_(None)))) or 0
    active_users = (
        await db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.status == "active", User.deleted_at.is_(None))
        )
    ) or 0
    suspended_users = (
        await db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.status.in_(("suspended", "banned")), User.deleted_at.is_(None))
        )
    ) or 0

    def _listing_count(status: str | None = None):
        stmt = select(func.count()).select_from(Listing).where(Listing.deleted_at.is_(None))
        if status:
            stmt = stmt.where(Listing.status == status)
        return stmt

    total_ads = (await db.scalar(_listing_count())) or 0
    active_ads = (await db.scalar(_listing_count("active"))) or 0
    pending_ads = (await db.scalar(_listing_count("pending"))) or 0
    sold_ads = (await db.scalar(_listing_count("sold"))) or 0
    rejected_ads = (await db.scalar(_listing_count("rejected"))) or 0
    open_reports = (
        await db.scalar(
            select(func.count()).select_from(ListingReport).where(ListingReport.status == "open")
        )
    ) or 0
    total_categories = (await db.scalar(select(func.count()).select_from(Category))) or 0
    total_audit_logs = (await db.scalar(select(func.count()).select_from(AuditLog))) or 0

    return {
        "users": {
            "total": total_users,
            "active": active_users,
            "suspended_or_banned": suspended_users,
        },
        "listings": {
            "total": total_ads,
            "active": active_ads,
            "pending": pending_ads,
            "sold": sold_ads,
            "rejected": rejected_ads,
        },
        "reports": {"open": open_reports},
        "categories": {"total": total_categories},
        "audit_logs": {"total": total_audit_logs},
    }


async def list_admin_users(
    db: AsyncSession, *, q: str | None = None, status: str | None = None, page: int = 1, limit: int = 20
) -> tuple[list[dict], int]:
    stmt = select(User).where(User.deleted_at.is_(None))
    count_stmt = select(func.count()).select_from(User).where(User.deleted_at.is_(None))
    if status:
        stmt = stmt.where(User.status == status)
        count_stmt = count_stmt.where(User.status == status)
    if q:
        like = f"%{q.strip()}%"
        cond = (User.email.ilike(like)) | (User.phone.ilike(like))
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    total = (await db.scalar(count_stmt)) or 0
    rows = (
        await db.scalars(
            stmt.order_by(User.created_at.desc()).offset((page - 1) * limit).limit(limit)
        )
    ).all()
    return [serialize_user(u) for u in rows], total


async def update_user_status(
    db: AsyncSession,
    *,
    actor: User,
    target_user_id: str,
    new_status: str,
    note: str | None = None,
    ip_address: str | None = None,
) -> dict:
    if actor.id == target_user_id and new_status != "active":
        raise ForbiddenError("CANNOT_SUSPEND_SELF", "You cannot suspend or ban your own account.")
    target = await db.scalar(
        select(User).where(User.id == target_user_id, User.deleted_at.is_(None))
    )
    if target is None:
        raise NotFoundError("USER_NOT_FOUND", "User not found.")
    if new_status == "banned" and "super_admin" not in user_role_codes(actor):
        raise ForbiddenError("PERMISSION_DENIED", "Only super_admin can permanently ban accounts.")

    before = {"status": target.status}
    target.status = new_status
    if new_status in ("suspended", "banned"):
        await logout_all_sessions(db, target.id, commit=False)
    await record_audit(
        db,
        actor=actor,
        action=f"user.status.{new_status}",
        resource_type="user",
        resource_id=target.id,
        before_state=before,
        after_state={"status": new_status},
        note=note,
        ip_address=ip_address,
    )
    await db.commit()
    reloaded = await db.scalar(
        select(User).where(User.id == target.id).execution_options(populate_existing=True)
    )
    assert reloaded is not None
    return serialize_user(reloaded)


async def update_user_verification(
    db: AsyncSession,
    *,
    actor: User,
    target_user_id: str,
    is_verified_seller: bool | None,
    is_verified_business: bool | None,
    note: str | None = None,
    ip_address: str | None = None,
) -> dict:
    target = await db.scalar(
        select(User).where(User.id == target_user_id, User.deleted_at.is_(None))
    )
    if target is None:
        raise NotFoundError("USER_NOT_FOUND", "User not found.")
    before = {
        "is_verified_seller": target.is_verified_seller,
        "is_verified_business": target.is_verified_business,
    }
    if is_verified_seller is not None:
        target.is_verified_seller = is_verified_seller
    if is_verified_business is not None:
        target.is_verified_business = is_verified_business
    after = {
        "is_verified_seller": target.is_verified_seller,
        "is_verified_business": target.is_verified_business,
    }
    await record_audit(
        db,
        actor=actor,
        action="user.verify",
        resource_type="user",
        resource_id=target.id,
        before_state=before,
        after_state=after,
        note=note,
        ip_address=ip_address,
    )
    await db.commit()
    return serialize_user(target)


async def update_user_roles(
    db: AsyncSession,
    *,
    actor: User,
    target_user_id: str,
    role_codes: list[str],
    note: str | None = None,
    ip_address: str | None = None,
) -> dict:
    if "super_admin" not in user_role_codes(actor):
        raise ForbiddenError("PERMISSION_DENIED", "Only super_admin can modify user roles.")
    target = await db.scalar(
        select(User).where(User.id == target_user_id, User.deleted_at.is_(None))
    )
    if target is None:
        raise NotFoundError("USER_NOT_FOUND", "User not found.")

    before_roles = user_role_codes(target)
    roles = (await db.scalars(select(Role).where(Role.code.in_(role_codes)))).all()
    if len(roles) != len(set(role_codes)):
        found = {r.code for r in roles}
        missing = sorted(set(role_codes) - found)
        raise NotFoundError("ROLE_NOT_FOUND", f"Unknown roles: {missing}")

    await db.execute(delete(UserRole).where(UserRole.user_id == target.id))
    for role in roles:
        db.add(UserRole(user_id=target.id, role_id=role.id))
    after_roles = sorted({r.code for r in roles})
    await record_audit(
        db,
        actor=actor,
        action="user.roles.update",
        resource_type="user",
        resource_id=target.id,
        before_state={"roles": before_roles},
        after_state={"roles": after_roles},
        note=note,
        ip_address=ip_address,
    )
    await db.commit()
    reloaded = await db.scalar(
        select(User).where(User.id == target.id).execution_options(populate_existing=True)
    )
    assert reloaded is not None
    return serialize_user(reloaded)


async def list_moderation_listings(
    db: AsyncSession,
    *,
    status: str | None = None,
    q: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[dict], int]:
    stmt = select(Listing).where(Listing.deleted_at.is_(None))
    count_stmt = select(func.count()).select_from(Listing).where(Listing.deleted_at.is_(None))
    if status:
        stmt = stmt.where(Listing.status == status)
        count_stmt = count_stmt.where(Listing.status == status)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Listing.title.ilike(like))
        count_stmt = count_stmt.where(Listing.title.ilike(like))
    total = (await db.scalar(count_stmt)) or 0
    rows = (
        await db.scalars(
            stmt.order_by(Listing.created_at.desc()).offset((page - 1) * limit).limit(limit)
        )
    ).all()
    return [serialize_listing(r, include_private=True) for r in rows], total


async def moderate_listing(
    db: AsyncSession,
    *,
    actor: User,
    listing_id: str,
    decision: str,
    reason_code: str | None = None,
    note: str | None = None,
    ip_address: str | None = None,
) -> dict:
    before_listing = await db.get(Listing, listing_id)
    if before_listing is None or before_listing.deleted_at is not None:
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")
    before_status = before_listing.status
    target_map = {"approve": "active", "reject": "rejected", "remove": "removed"}
    target_status = target_map[decision]

    updated = await transition_listing_status(
        db,
        listing_id,
        target_status,
        actor=actor,
        require_owner=False,
        reason_code=reason_code,
        note=note,
    )
    await record_audit(
        db,
        actor=actor,
        action=f"listing.{decision}",
        resource_type="listing",
        resource_id=listing_id,
        before_state={"status": before_status},
        after_state={"status": target_status},
        note=note,
        ip_address=ip_address,
    )
    await db.commit()
    try:
        from app.modules.notifications.service import notify_user

        label_map = {
            "approve": ("বিজ্ঞাপন অনুমোদিত হয়েছে", "listing.approved", "আপনার বিজ্ঞাপনটি এখন লাইভ রয়েছে।"),
            "reject": ("বিজ্ঞাপন প্রত্যাখ্যান করা হয়েছে", "listing.rejected", note or "দয়া করে তথ্য যাচাই করে পুনরায় জমা দিন।"),
            "remove": ("বিজ্ঞাপন সরানো হয়েছে", "listing.removed", note or "নীতিমালা ভঙ্গের কারণে বিজ্ঞাপনটি সরানো হয়েছে।"),
        }
        title, event_type, body = label_map[decision]
        await notify_user(
            db,
            user_id=before_listing.seller_id,
            event_type=event_type,
            title=title,
            body=f"“{before_listing.title[:80]}” — {body}",
            link_url="/dashboard",
            data={"listing_id": listing_id, "status": target_status},
        )
    except Exception:
        pass
    return updated


async def list_reports(
    db: AsyncSession, *, status: str | None = None, page: int = 1, limit: int = 20
) -> tuple[list[dict], int]:
    stmt = select(ListingReport)
    count_stmt = select(func.count()).select_from(ListingReport)
    if status:
        stmt = stmt.where(ListingReport.status == status)
        count_stmt = count_stmt.where(ListingReport.status == status)
    total = (await db.scalar(count_stmt)) or 0
    rows = (
        await db.scalars(
            stmt.order_by(ListingReport.created_at.desc()).offset((page - 1) * limit).limit(limit)
        )
    ).all()
    items = []
    for r in rows:
        ad = await db.get(Listing, r.listing_id)
        items.append(
            {
                "id": r.id,
                "listing_id": r.listing_id,
                "listing_title": ad.title if ad else "(Deleted)",
                "listing_slug": ad.slug if ad else None,
                "reporter_id": r.reporter_id,
                "reason": r.reason,
                "details": r.details,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
        )
    return items, total


async def resolve_report(
    db: AsyncSession,
    *,
    actor: User,
    report_id: str,
    new_status: str,
    note: str | None = None,
    ip_address: str | None = None,
) -> dict:
    report = await db.get(ListingReport, report_id)
    if report is None:
        raise NotFoundError("REPORT_NOT_FOUND", "Report not found.")
    before = {"status": report.status}
    report.status = new_status
    await record_audit(
        db,
        actor=actor,
        action=f"report.{new_status}",
        resource_type="listing_report",
        resource_id=report.id,
        before_state=before,
        after_state={"status": new_status},
        note=note,
        ip_address=ip_address,
    )
    await db.commit()
    return {"id": report.id, "status": report.status}


async def list_settings(db: AsyncSession) -> list[dict]:
    await ensure_default_settings(db)
    rows = (await db.scalars(select(SystemSetting).order_by(SystemSetting.key))).all()
    return [
        {
            "key": r.key,
            "value": r.value_json.get("value"),
            "description": r.description,
            "updated_by": r.updated_by,
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


async def update_setting(
    db: AsyncSession,
    *,
    actor: User,
    key: str,
    value: object,
    description: str | None = None,
    ip_address: str | None = None,
) -> dict:
    await ensure_default_settings(db)
    row = await db.get(SystemSetting, key)
    before = {"value": row.value_json.get("value")} if row else None
    if row is None:
        row = SystemSetting(
            key=key,
            value_json={"value": value},
            description=description,
            updated_by=actor.id,
        )
        db.add(row)
    else:
        row.value_json = {"value": value}
        if description is not None:
            row.description = description
        row.updated_by = actor.id
    await record_audit(
        db,
        actor=actor,
        action="setting.update",
        resource_type="system_setting",
        resource_id=key,
        before_state=before,
        after_state={"value": value},
        ip_address=ip_address,
    )
    await db.commit()
    return {
        "key": row.key,
        "value": row.value_json.get("value"),
        "description": row.description,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat(),
    }


async def list_audit_logs(
    db: AsyncSession,
    *,
    action: str | None = None,
    resource_type: str | None = None,
    page: int = 1,
    limit: int = 30,
) -> tuple[list[dict], int]:
    stmt = select(AuditLog)
    count_stmt = select(func.count()).select_from(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"%{action.strip()}%"))
        count_stmt = count_stmt.where(AuditLog.action.ilike(f"%{action.strip()}%"))
    if resource_type:
        stmt = stmt.where(AuditLog.resource_type == resource_type)
        count_stmt = count_stmt.where(AuditLog.resource_type == resource_type)
    total = (await db.scalar(count_stmt)) or 0
    rows = (
        await db.scalars(
            stmt.order_by(AuditLog.created_at.desc()).offset((page - 1) * limit).limit(limit)
        )
    ).all()
    return [
        {
            "id": r.id,
            "actor_id": r.actor_id,
            "actor_email": r.actor_email,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "before_state": r.before_state,
            "after_state": r.after_state,
            "note": r.note,
            "ip_address": r.ip_address,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ], total

import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.modules.admin.service import record_audit
from app.modules.auth.models import User
from app.modules.auth.service import user_permission_codes
from app.modules.listings.models import Listing
from app.modules.listings.service import serialize_listing
from app.modules.stores.models import (
    Store,
    StoreBranch,
    StoreFollower,
    StoreLead,
    StoreMember,
    StoreReview,
)


def _slugify_store(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", name.lower()).strip("-")[:50] or "store"
    return f"{clean}-{uuid.uuid4().hex[:6]}"


def serialize_store(store: Store) -> dict[str, Any]:
    return {
        "id": store.id,
        "owner_id": store.owner_id,
        "slug": store.slug,
        "name": store.name,
        "business_type": store.business_type,
        "description": store.description,
        "logo_url": store.logo_url,
        "cover_url": store.cover_url,
        "address": store.address,
        "contact_phone": store.contact_phone,
        "contact_email": store.contact_email,
        "website_url": store.website_url,
        "social_links": store.social_links,
        "opening_hours": store.opening_hours,
        "is_verified": store.is_verified,
        "verification_status": store.verification_status,
        "status": store.status,
        "followers_count": store.followers_count,
        "rating_avg": round(float(store.rating_avg), 2),
        "reviews_count": store.reviews_count,
        "created_at": store.created_at.isoformat(),
    }


async def _get_store_or_404(db: AsyncSession, slug_or_id: str) -> Store:
    store = await db.scalar(
        select(Store).where(
            (Store.id == slug_or_id) | (Store.slug == slug_or_id),
            Store.deleted_at.is_(None),
        )
    )
    if store is None:
        raise NotFoundError("STORE_NOT_FOUND", "Store not found.")
    return store


async def _require_store_role(
    db: AsyncSession, store_id: str, user: User, allowed_roles: set[str]
) -> Store:
    store = await _get_store_or_404(db, store_id)
    if store.owner_id == user.id or "moderation:approve" in user_permission_codes(user):
        return store
    member = await db.scalar(
        select(StoreMember).where(
            StoreMember.store_id == store.id,
            StoreMember.user_id == user.id,
        )
    )
    if member is None or member.role not in allowed_roles:
        raise ForbiddenError("PERMISSION_DENIED", "Insufficient store team permissions.")
    return store


async def create_store(db: AsyncSession, owner: User, payload: dict[str, Any]) -> dict[str, Any]:
    store = Store(
        owner_id=owner.id,
        slug=_slugify_store(payload["name"]),
        name=payload["name"].strip(),
        business_type=payload.get("business_type", "general"),
        description=payload.get("description"),
        logo_url=payload.get("logo_url"),
        cover_url=payload.get("cover_url"),
        address=payload.get("address"),
        contact_phone=payload.get("contact_phone") or owner.phone,
        contact_email=payload.get("contact_email") or owner.email,
        website_url=payload.get("website_url"),
        social_links=payload.get("social_links") or {},
        opening_hours=payload.get("opening_hours") or {},
    )
    db.add(store)
    await db.flush()
    db.add(StoreMember(store_id=store.id, user_id=owner.id, role="owner"))
    await db.commit()
    await db.refresh(store)
    return serialize_store(store)


async def list_stores(
    db: AsyncSession,
    *,
    q: str | None = None,
    business_type: str | None = None,
    verified_only: bool = False,
    limit: int = 20,
) -> list[dict[str, Any]]:
    stmt = select(Store).where(Store.deleted_at.is_(None), Store.status == "active")
    if q and q.strip():
        stmt = stmt.where(Store.name.ilike(f"%{q.strip()}%"))
    if business_type:
        stmt = stmt.where(Store.business_type == business_type)
    if verified_only:
        stmt = stmt.where(Store.is_verified.is_(True))
    rows = (
        await db.scalars(stmt.order_by(Store.is_verified.desc(), Store.followers_count.desc()).limit(limit))
    ).all()
    return [serialize_store(s) for s in rows]


async def list_my_stores(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    member_store_ids = list(
        (await db.scalars(select(StoreMember.store_id).where(StoreMember.user_id == user_id))).all()
    )
    stmt = select(Store).where(Store.deleted_at.is_(None))
    if member_store_ids:
        stmt = stmt.where((Store.owner_id == user_id) | (Store.id.in_(member_store_ids)))
    else:
        stmt = stmt.where(Store.owner_id == user_id)
    rows = (await db.scalars(stmt.order_by(Store.created_at.desc()))).all()
    return [serialize_store(s) for s in rows]


async def get_storefront_detail(db: AsyncSession, slug_or_id: str) -> dict[str, Any]:
    store = await _get_store_or_404(db, slug_or_id)
    branches = (
        await db.scalars(
            select(StoreBranch)
            .where(StoreBranch.store_id == store.id)
            .order_by(StoreBranch.is_primary.desc(), StoreBranch.created_at.asc())
        )
    ).all()
    member_ids = list(
        (await db.scalars(select(StoreMember.user_id).where(StoreMember.store_id == store.id))).all()
    )
    seller_ids = list({store.owner_id, *member_ids})
    listings = (
        await db.scalars(
            select(Listing)
            .where(
                Listing.seller_id.in_(seller_ids),
                Listing.deleted_at.is_(None),
                Listing.status == "active",
            )
            .order_by(Listing.created_at.desc())
            .limit(24)
        )
    ).all()
    data = serialize_store(store)
    data["branches"] = [
        {
            "id": b.id,
            "name": b.name,
            "address": b.address,
            "area_label": b.area_label,
            "phone": b.phone,
            "opening_hours": b.opening_hours,
            "is_primary": b.is_primary,
        }
        for b in branches
    ]
    data["listings"] = [serialize_listing(l, include_private=False) for l in listings]
    return data


async def update_store(
    db: AsyncSession, store_id: str, user: User, updates: dict[str, Any]
) -> dict[str, Any]:
    store = await _require_store_role(db, store_id, user, {"owner", "manager"})
    for k, v in updates.items():
        if v is not None:
            setattr(store, k, v)
    await db.commit()
    await db.refresh(store)
    return serialize_store(store)


async def add_branch(
    db: AsyncSession, store_id: str, user: User, payload: dict[str, Any]
) -> dict[str, Any]:
    store = await _require_store_role(db, store_id, user, {"owner", "manager"})
    branch = StoreBranch(store_id=store.id, **payload)
    db.add(branch)
    await db.commit()
    await db.refresh(branch)
    return {
        "id": branch.id,
        "store_id": branch.store_id,
        "name": branch.name,
        "address": branch.address,
        "area_label": branch.area_label,
        "phone": branch.phone,
        "is_primary": branch.is_primary,
    }


async def add_member(
    db: AsyncSession, store_id: str, actor: User, payload: dict[str, Any]
) -> dict[str, Any]:
    store = await _require_store_role(db, store_id, actor, {"owner", "manager"})
    target_user = await db.get(User, payload["user_id"])
    if target_user is None:
        raise NotFoundError("USER_NOT_FOUND", "Target user not found.")
    existing = await db.scalar(
        select(StoreMember).where(
            StoreMember.store_id == store.id,
            StoreMember.user_id == target_user.id,
        )
    )
    if existing is not None:
        existing.role = payload["role"]
        row = existing
    else:
        row = StoreMember(store_id=store.id, user_id=target_user.id, role=payload["role"])
        db.add(row)
    await db.commit()
    await db.refresh(row)
    return {"id": row.id, "store_id": row.store_id, "user_id": row.user_id, "role": row.role}


async def list_members(db: AsyncSession, store_id: str, actor: User) -> list[dict[str, Any]]:
    store = await _require_store_role(
        db, store_id, actor, {"owner", "manager", "sales_agent", "inventory_editor"}
    )
    rows = (
        await db.scalars(select(StoreMember).where(StoreMember.store_id == store.id))
    ).all()
    return [
        {"id": r.id, "user_id": r.user_id, "role": r.role, "created_at": r.created_at.isoformat()}
        for r in rows
    ]


async def follow_store(db: AsyncSession, store_id: str, user_id: str) -> dict[str, Any]:
    store = await _get_store_or_404(db, store_id)
    existing = await db.scalar(
        select(StoreFollower).where(
            StoreFollower.store_id == store.id, StoreFollower.user_id == user_id
        )
    )
    if existing is None:
        db.add(StoreFollower(store_id=store.id, user_id=user_id))
        store.followers_count += 1
        await db.commit()
    return {"following": True, "followers_count": store.followers_count}


async def unfollow_store(db: AsyncSession, store_id: str, user_id: str) -> dict[str, Any]:
    store = await _get_store_or_404(db, store_id)
    existing = await db.scalar(
        select(StoreFollower).where(
            StoreFollower.store_id == store.id, StoreFollower.user_id == user_id
        )
    )
    if existing is not None:
        await db.delete(existing)
        if store.followers_count > 0:
            store.followers_count -= 1
        await db.commit()
    return {"following": False, "followers_count": store.followers_count}


async def _recompute_store_rating(db: AsyncSession, store: Store) -> None:
    row = (
        await db.execute(
            select(func.avg(StoreReview.rating), func.count(StoreReview.id)).where(
                StoreReview.store_id == store.id, StoreReview.status == "published"
            )
        )
    ).one()
    store.rating_avg = float(row[0] or 0.0)
    store.reviews_count = int(row[1] or 0)


async def submit_review(
    db: AsyncSession, store_id: str, reviewer: User, payload: dict[str, Any]
) -> dict[str, Any]:
    store = await _get_store_or_404(db, store_id)
    if store.owner_id == reviewer.id:
        raise ConflictError("SELF_REVIEW", "You cannot review your own store.")
    row = await db.scalar(
        select(StoreReview).where(
            StoreReview.store_id == store.id, StoreReview.reviewer_id == reviewer.id
        )
    )
    if row is None:
        row = StoreReview(
            store_id=store.id,
            reviewer_id=reviewer.id,
            rating=payload["rating"],
            comment=payload.get("comment"),
        )
        db.add(row)
    else:
        row.rating = payload["rating"]
        row.comment = payload.get("comment")
    await db.flush()
    await _recompute_store_rating(db, store)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "rating": row.rating,
        "comment": row.comment,
        "owner_reply": row.owner_reply,
        "store_rating_avg": round(store.rating_avg, 2),
        "store_reviews_count": store.reviews_count,
    }


async def reply_to_review(
    db: AsyncSession, store_id: str, review_id: str, actor: User, owner_reply: str
) -> dict[str, Any]:
    store = await _require_store_role(db, store_id, actor, {"owner", "manager"})
    review = await db.scalar(
        select(StoreReview).where(StoreReview.id == review_id, StoreReview.store_id == store.id)
    )
    if review is None:
        raise NotFoundError("REVIEW_NOT_FOUND", "Store review not found.")
    review.owner_reply = owner_reply.strip()
    await db.commit()
    return {"id": review.id, "owner_reply": review.owner_reply}


async def list_reviews(db: AsyncSession, store_id: str) -> list[dict[str, Any]]:
    store = await _get_store_or_404(db, store_id)
    rows = (
        await db.scalars(
            select(StoreReview)
            .where(StoreReview.store_id == store.id, StoreReview.status == "published")
            .order_by(StoreReview.created_at.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "reviewer_id": r.reviewer_id,
            "rating": r.rating,
            "comment": r.comment,
            "owner_reply": r.owner_reply,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


async def create_lead(
    db: AsyncSession, store_id: str, buyer: User | None, payload: dict[str, Any]
) -> dict[str, Any]:
    store = await _get_store_or_404(db, store_id)
    lead = StoreLead(
        store_id=store.id,
        listing_id=payload.get("listing_id"),
        buyer_id=buyer.id if buyer else None,
        name=payload["name"].strip(),
        phone=payload["phone"].strip(),
        message=payload["message"].strip(),
        source=payload.get("source", "storefront"),
        status="new",
    )
    db.add(lead)
    await db.commit()
    await db.refresh(lead)
    return {"id": lead.id, "store_id": lead.store_id, "status": lead.status}


async def list_leads(db: AsyncSession, store_id: str, actor: User) -> list[dict[str, Any]]:
    store = await _require_store_role(db, store_id, actor, {"owner", "manager", "sales_agent"})
    rows = (
        await db.scalars(
            select(StoreLead)
            .where(StoreLead.store_id == store.id)
            .order_by(StoreLead.created_at.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "listing_id": r.listing_id,
            "name": r.name,
            "phone": r.phone,
            "message": r.message,
            "source": r.source,
            "status": r.status,
            "assigned_to_id": r.assigned_to_id,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


async def update_lead(
    db: AsyncSession, store_id: str, lead_id: str, actor: User, updates: dict[str, Any]
) -> dict[str, Any]:
    store = await _require_store_role(db, store_id, actor, {"owner", "manager", "sales_agent"})
    lead = await db.scalar(
        select(StoreLead).where(StoreLead.id == lead_id, StoreLead.store_id == store.id)
    )
    if lead is None:
        raise NotFoundError("LEAD_NOT_FOUND", "Lead not found.")
    if updates.get("status"):
        lead.status = updates["status"]
    if "assigned_to_id" in updates and updates["assigned_to_id"] is not None:
        lead.assigned_to_id = updates["assigned_to_id"]
    await db.commit()
    return {"id": lead.id, "status": lead.status, "assigned_to_id": lead.assigned_to_id}


async def get_store_analytics(db: AsyncSession, store_id: str, actor: User) -> dict[str, Any]:
    store = await _require_store_role(
        db, store_id, actor, {"owner", "manager", "sales_agent", "inventory_editor"}
    )
    member_ids = list(
        (await db.scalars(select(StoreMember.user_id).where(StoreMember.store_id == store.id))).all()
    )
    seller_ids = list({store.owner_id, *member_ids})
    listings = (
        await db.scalars(
            select(Listing).where(Listing.seller_id.in_(seller_ids), Listing.deleted_at.is_(None))
        )
    ).all()
    leads_rows = (
        await db.execute(
            select(StoreLead.status, func.count(StoreLead.id))
            .where(StoreLead.store_id == store.id)
            .group_by(StoreLead.status)
        )
    ).all()
    leads_by_status = {str(st): int(cnt) for st, cnt in leads_rows}
    return {
        "store_id": store.id,
        "followers_count": store.followers_count,
        "rating_avg": round(store.rating_avg, 2),
        "reviews_count": store.reviews_count,
        "active_ads": sum(1 for l in listings if l.status == "active"),
        "sold_ads": sum(1 for l in listings if l.status == "sold"),
        "pending_ads": sum(1 for l in listings if l.status == "pending"),
        "total_views": sum(l.views_count for l in listings),
        "total_phone_reveals": sum(l.phone_reveals_count for l in listings),
        "leads_by_status": leads_by_status,
        "total_leads": sum(leads_by_status.values()),
    }


async def verify_store_admin(
    db: AsyncSession, store_id: str, admin: User, status: str, note: str | None
) -> dict[str, Any]:
    store = await _get_store_or_404(db, store_id)
    before = {"verification_status": store.verification_status, "is_verified": store.is_verified}
    store.verification_status = status
    store.is_verified = status == "verified"
    await record_audit(
        db,
        actor=admin,
        action="store.verify",
        resource_type="store",
        resource_id=store.id,
        before_state=before,
        after_state={"verification_status": store.verification_status, "is_verified": store.is_verified},
        note=note,
    )
    await db.commit()
    return serialize_store(store)

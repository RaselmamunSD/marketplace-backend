import re
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import utcnow
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationAppError,
)
from app.modules.auth.models import User
from app.modules.auth.service import user_permission_codes
from app.modules.categories.models import Category
from app.modules.categories.service import validate_listing_attributes
from app.modules.listings.models import (
    Favorite,
    Listing,
    ListingAttribute,
    ListingImage,
    ListingLocation,
    ListingReport,
    ListingStatusHistory,
)
from app.modules.locations.service import get_area_hierarchy
from app.modules.media.models import MediaAsset

QUOTA_STATUSES = ("active", "pending", "reserved")
PUBLIC_STATUSES = ("active", "reserved", "sold")

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"pending", "active"},
    "pending": {"approved", "active", "rejected"},
    "approved": {"active"},
    "rejected": {"pending", "archived"},
    "active": {"paused", "reserved", "sold", "expired", "removed"},
    "paused": {"active", "expired"},
    "reserved": {"active", "sold"},
    "sold": {"archived"},
    "expired": {"pending", "active", "archived"},
    "removed": {"pending"},
    "archived": set(),
}


def _slugify(title: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")[:60] or "listing"
    return f"{clean}-{uuid.uuid4().hex[:8]}"


def serialize_listing(listing: Listing, *, include_private: bool = False) -> dict:
    loc = listing.location
    data = {
        "id": listing.id,
        "seller_id": listing.seller_id,
        "category_id": listing.category_id,
        "slug": listing.slug,
        "title": listing.title,
        "description": listing.description,
        "price_bdt": float(listing.price_bdt) if listing.price_bdt is not None else None,
        "price_type": listing.price_type,
        "condition": listing.condition,
        "status": listing.status,
        "brand": listing.brand,
        "model": listing.model,
        "delivery_available": listing.delivery_available,
        "show_phone": listing.show_phone,
        "preferred_contact": listing.preferred_contact,
        "is_sponsored": listing.is_sponsored,
        "views_count": listing.views_count,
        "favorites_count": listing.favorites_count,
        "phone_reveals_count": listing.phone_reveals_count,
        "seo_robots": "index, follow" if listing.status in ("active", "reserved") else "noindex, follow",
        "attributes": {a.attribute_code: a.value_json for a in listing.attributes},
        "images": [
            {
                "id": img.id,
                "media_id": img.media_id,
                "url": img.url,
                "thumb_url": img.thumb_url,
                "sort_order": img.sort_order,
                "is_cover": img.is_cover,
            }
            for img in sorted(listing.images, key=lambda i: i.sort_order)
        ],
        "location": (
            {
                "division_id": loc.division_id,
                "district_id": loc.district_id,
                "upazila_id": loc.upazila_id,
                "area_id": loc.area_id,
                "public_area_label": loc.public_area_label,
                "lat": loc.approx_lat,
                "lon": loc.approx_lon,
            }
            if loc
            else None
        ),
        "published_at": listing.published_at.isoformat() if listing.published_at else None,
        "expires_at": listing.expires_at.isoformat() if listing.expires_at else None,
        "created_at": listing.created_at.isoformat(),
        "updated_at": listing.updated_at.isoformat(),
    }
    if include_private:
        data["contact_phone"] = listing.contact_phone
    return data


async def _record_history(
    db: AsyncSession,
    *,
    listing_id: str,
    from_status: str | None,
    to_status: str,
    actor_id: str,
    reason_code: str | None = None,
    note: str | None = None,
) -> None:
    db.add(
        ListingStatusHistory(
            listing_id=listing_id,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor_id,
            reason_code=reason_code,
            note=note,
        )
    )


async def _check_quota(db: AsyncSession, seller_id: str, category: Category) -> None:
    count = await db.scalar(
        select(func.count())
        .select_from(Listing)
        .where(
            Listing.seller_id == seller_id,
            Listing.category_id == category.id,
            Listing.status.in_(QUOTA_STATUSES),
            Listing.deleted_at.is_(None),
        )
    )
    if (count or 0) >= category.free_ad_limit:
        raise ConflictError(
            "LISTING_QUOTA_EXCEEDED",
            f"Free limit ({category.free_ad_limit}) reached for category '{category.slug}'.",
        )


async def _attach_media(
    db: AsyncSession, listing_id: str, owner_id: str, media_ids: list[str]
) -> None:
    for idx, media_id in enumerate(media_ids):
        asset = await db.get(MediaAsset, media_id)
        if asset is None or asset.deleted_at is not None:
            raise NotFoundError("MEDIA_NOT_FOUND", f"Media asset '{media_id}' not found.")
        if asset.owner_id != owner_id:
            raise ForbiddenError("PERMISSION_DENIED", "Cannot attach another user's media asset.")
        db.add(
            ListingImage(
                listing_id=listing_id,
                media_id=asset.id,
                url=asset.public_url,
                thumb_url=asset.thumb_url,
                sort_order=idx,
                is_cover=(idx == 0),
            )
        )


async def _reload_listing(db: AsyncSession, listing_id: str) -> Listing:
    reloaded = await db.scalar(
        select(Listing).where(Listing.id == listing_id).execution_options(populate_existing=True)
    )
    assert reloaded is not None
    return reloaded


async def _sync_search(db: AsyncSession, listing_id: str) -> None:
    # Deferred imports avoid circular module coupling
    from app.modules.embeddings.service import sync_listing_embeddings_safe
    from app.modules.search.service import sync_listing_to_index

    await sync_listing_to_index(db, listing_id)
    await sync_listing_embeddings_safe(db, listing_id)


async def create_listing(db: AsyncSession, seller: User, payload: dict) -> dict:
    settings = get_settings()
    category = await db.get(Category, payload["category_id"])
    if category is None or not category.is_active:
        raise NotFoundError("CATEGORY_NOT_FOUND", "Category not found or inactive.")
    if category.is_regulated and not settings.feature_overseas_jobs:
        raise ForbiddenError("FEATURE_DISABLED", "This regulated category is currently disabled.")
    if payload["condition"] not in category.allowed_conditions:
        raise ValidationAppError(
            "INVALID_CONDITION",
            f"Condition '{payload['condition']}' is not allowed in this category.",
        )

    validated_attrs = await validate_listing_attributes(db, category, payload.get("attributes", {}))
    loc_h = await get_area_hierarchy(db, payload["area_id"])

    submit = payload.get("submit_for_review", False)
    target_status = "draft"
    if submit:
        await _check_quota(db, seller.id, category)
        target_status = (
            "pending"
            if (category.requires_approval or settings.require_ad_pre_moderation)
            else "active"
        )

    now = utcnow()
    listing = Listing(
        seller_id=seller.id,
        category_id=category.id,
        slug=_slugify(payload["title"]),
        title=payload["title"].strip(),
        description=payload["description"].strip(),
        price_bdt=payload.get("price_bdt"),
        price_type=payload["price_type"],
        condition=payload["condition"],
        status=target_status,
        brand=payload.get("brand"),
        model=payload.get("model"),
        delivery_available=payload.get("delivery_available", False),
        show_phone=payload.get("show_phone", True),
        contact_phone=payload.get("contact_phone") or seller.phone,
        preferred_contact=payload.get("preferred_contact", "both"),
        published_at=now if target_status == "active" else None,
        expires_at=(
            now + timedelta(days=category.default_expiry_days) if target_status == "active" else None
        ),
    )
    db.add(listing)
    await db.flush()

    for attr, val in validated_attrs:
        db.add(
            ListingAttribute(
                listing_id=listing.id,
                attribute_id=attr.id,
                attribute_code=attr.code,
                value_json=val,
                value_text=str(val).lower(),
            )
        )

    if payload.get("media_ids"):
        await _attach_media(db, listing.id, seller.id, payload["media_ids"])

    area = loc_h["area"]
    district = loc_h["district"]
    upazila = loc_h["upazila"]
    division = loc_h["division"]
    label_parts = [area.name_en]
    if district:
        label_parts.append(district.name_en)
    db.add(
        ListingLocation(
            listing_id=listing.id,
            division_id=division.id if division else "",
            district_id=district.id if district else "",
            upazila_id=upazila.id if upazila else "",
            area_id=area.id,
            public_area_label=", ".join(label_parts),
            approx_lat=area.lat,
            approx_lon=area.lon,
            exact_lat=payload.get("exact_lat"),
            exact_lon=payload.get("exact_lon"),
        )
    )
    await _record_history(
        db, listing_id=listing.id, from_status=None, to_status=target_status, actor_id=seller.id
    )
    await db.commit()
    await _sync_search(db, listing.id)
    return serialize_listing(await _reload_listing(db, listing.id), include_private=True)


async def _get_listing_or_404(db: AsyncSession, slug_or_id: str) -> Listing:
    listing = await db.scalar(
        select(Listing).where(
            (Listing.id == slug_or_id) | (Listing.slug == slug_or_id),
            Listing.deleted_at.is_(None),
        )
    )
    if listing is None:
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")
    return listing


async def get_listing_detail(
    db: AsyncSession, slug_or_id: str, *, viewer: User | None = None
) -> dict:
    listing = await _get_listing_or_404(db, slug_or_id)
    is_owner = viewer is not None and viewer.id == listing.seller_id
    is_mod = viewer is not None and "moderation:approve" in user_permission_codes(viewer)
    if listing.status not in PUBLIC_STATUSES and not (is_owner or is_mod):
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")
    if not is_owner and listing.status in ("active", "reserved"):
        listing.views_count += 1
        await db.commit()
        listing = await _reload_listing(db, listing.id)
    return serialize_listing(listing, include_private=(is_owner or is_mod))


async def list_public_listings(
    db: AsyncSession,
    *,
    category_id: str | None = None,
    since_hours: int | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[dict], int]:
    stmt = select(Listing).where(Listing.status == "active", Listing.deleted_at.is_(None))
    count_stmt = (
        select(func.count())
        .select_from(Listing)
        .where(Listing.status == "active", Listing.deleted_at.is_(None))
    )
    if category_id:
        stmt = stmt.where(Listing.category_id == category_id)
        count_stmt = count_stmt.where(Listing.category_id == category_id)
    if since_hours is not None and since_hours > 0:
        cutoff = utcnow() - timedelta(hours=since_hours)
        time_col = func.coalesce(Listing.published_at, Listing.created_at)
        stmt = stmt.where(time_col >= cutoff)
        count_stmt = count_stmt.where(time_col >= cutoff)
    total = (await db.scalar(count_stmt)) or 0
    rows = (
        await db.scalars(
            stmt.order_by(Listing.published_at.desc(), Listing.created_at.desc())
            .offset((page - 1) * limit)
            .limit(limit)
        )
    ).all()
    return [serialize_listing(r) for r in rows], total


async def list_my_listings(db: AsyncSession, seller_id: str) -> list[dict]:
    rows = (
        await db.scalars(
            select(Listing)
            .where(Listing.seller_id == seller_id, Listing.deleted_at.is_(None))
            .order_by(Listing.created_at.desc())
        )
    ).all()
    return [serialize_listing(r, include_private=True) for r in rows]


def _assert_owner(listing: Listing, user: User) -> None:
    if listing.seller_id != user.id:
        raise ForbiddenError("PERMISSION_DENIED", "You do not own this listing.")


async def update_listing(db: AsyncSession, listing_id: str, user: User, updates: dict) -> dict:
    listing = await _get_listing_or_404(db, listing_id)
    _assert_owner(listing, user)
    for field in (
        "title",
        "description",
        "price_bdt",
        "price_type",
        "condition",
        "brand",
        "model",
        "delivery_available",
        "show_phone",
        "preferred_contact",
    ):
        if field in updates and updates[field] is not None:
            setattr(listing, field, updates[field])

    if "attributes" in updates and updates["attributes"] is not None:
        category = await db.get(Category, listing.category_id)
        assert category is not None
        validated = await validate_listing_attributes(db, category, updates["attributes"])
        for existing in list(listing.attributes):
            await db.delete(existing)
        await db.flush()
        for attr, val in validated:
            db.add(
                ListingAttribute(
                    listing_id=listing.id,
                    attribute_id=attr.id,
                    attribute_code=attr.code,
                    value_json=val,
                    value_text=str(val).lower(),
                )
            )

    if "media_ids" in updates and updates["media_ids"] is not None:
        for existing_img in list(listing.images):
            await db.delete(existing_img)
        await db.flush()
        await _attach_media(db, listing.id, user.id, updates["media_ids"])

    await db.commit()
    await _sync_search(db, listing.id)
    return serialize_listing(await _reload_listing(db, listing.id), include_private=True)


async def transition_listing_status(
    db: AsyncSession,
    listing_id: str,
    target_status: str,
    *,
    actor: User,
    require_owner: bool = True,
    reason_code: str | None = None,
    note: str | None = None,
) -> dict:
    listing = await _get_listing_or_404(db, listing_id)
    if require_owner:
        _assert_owner(listing, actor)
    allowed = ALLOWED_TRANSITIONS.get(listing.status, set())
    if target_status not in allowed:
        raise ConflictError(
            "INVALID_STATUS_TRANSITION",
            f"Cannot transition listing from '{listing.status}' to '{target_status}'.",
        )
    old_status = listing.status
    if target_status in ("pending", "active") and old_status in ("draft", "expired"):
        category = await db.get(Category, listing.category_id)
        assert category is not None
        await _check_quota(db, listing.seller_id, category)
        if target_status == "active":
            listing.published_at = utcnow()
            listing.expires_at = utcnow() + timedelta(days=category.default_expiry_days)
    elif target_status == "active" and old_status == "pending":
        category = await db.get(Category, listing.category_id)
        assert category is not None
        listing.published_at = utcnow()
        listing.expires_at = utcnow() + timedelta(days=category.default_expiry_days)

    listing.status = target_status
    await _record_history(
        db,
        listing_id=listing.id,
        from_status=old_status,
        to_status=target_status,
        actor_id=actor.id,
        reason_code=reason_code,
        note=note,
    )
    await db.commit()
    await _sync_search(db, listing.id)
    return serialize_listing(await _reload_listing(db, listing.id), include_private=True)


async def publish_listing(db: AsyncSession, listing_id: str, user: User) -> dict:
    settings = get_settings()
    listing = await _get_listing_or_404(db, listing_id)
    category = await db.get(Category, listing.category_id)
    assert category is not None
    target = (
        "pending"
        if (category.requires_approval or settings.require_ad_pre_moderation)
        else "active"
    )
    return await transition_listing_status(db, listing_id, target, actor=user, require_owner=True)


async def delete_listing(db: AsyncSession, listing_id: str, user: User) -> dict:
    listing = await _get_listing_or_404(db, listing_id)
    _assert_owner(listing, user)
    listing.deleted_at = utcnow()
    await db.commit()
    await _sync_search(db, listing.id)
    return {"deleted": True, "id": listing_id}


async def duplicate_listing(db: AsyncSession, listing_id: str, user: User) -> dict:
    src = await _get_listing_or_404(db, listing_id)
    _assert_owner(src, user)
    loc = src.location
    copy_payload = {
        "category_id": src.category_id,
        "title": f"{src.title} (Copy)"[:160],
        "description": src.description,
        "price_bdt": float(src.price_bdt) if src.price_bdt is not None else None,
        "price_type": src.price_type,
        "condition": src.condition,
        "brand": src.brand,
        "model": src.model,
        "delivery_available": src.delivery_available,
        "show_phone": src.show_phone,
        "contact_phone": src.contact_phone,
        "preferred_contact": src.preferred_contact,
        "area_id": loc.area_id if loc else "",
        "attributes": {a.attribute_code: a.value_json for a in src.attributes},
        "media_ids": [img.media_id for img in src.images],
        "submit_for_review": False,
    }
    return await create_listing(db, user, copy_payload)


async def reveal_phone(db: AsyncSession, listing_id: str) -> dict:
    listing = await _get_listing_or_404(db, listing_id)
    if listing.status not in ("active", "reserved"):
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not active.")
    if not listing.show_phone or not listing.contact_phone:
        raise ForbiddenError("PHONE_HIDDEN", "Seller has chosen to hide their phone number.")
    listing.phone_reveals_count += 1
    await db.commit()
    return {"phone": listing.contact_phone}


async def add_favorite(db: AsyncSession, user_id: str, listing_id: str) -> dict:
    listing = await _get_listing_or_404(db, listing_id)
    existing = await db.scalar(
        select(Favorite).where(Favorite.user_id == user_id, Favorite.listing_id == listing_id)
    )
    if existing is None:
        db.add(Favorite(user_id=user_id, listing_id=listing_id))
        listing.favorites_count += 1
        await db.commit()
    return {"favorited": True}


async def remove_favorite(db: AsyncSession, user_id: str, listing_id: str) -> dict:
    existing = await db.scalar(
        select(Favorite).where(Favorite.user_id == user_id, Favorite.listing_id == listing_id)
    )
    if existing is not None:
        await db.delete(existing)
        listing = await db.get(Listing, listing_id)
        if listing and listing.favorites_count > 0:
            listing.favorites_count -= 1
        await db.commit()
    return {"favorited": False}


async def list_favorites(db: AsyncSession, user_id: str) -> list[dict]:
    rows = (
        await db.scalars(
            select(Listing)
            .join(Favorite, Favorite.listing_id == Listing.id)
            .where(Favorite.user_id == user_id, Listing.deleted_at.is_(None))
            .order_by(Favorite.created_at.desc())
        )
    ).all()
    return [serialize_listing(r) for r in rows]


async def report_listing(
    db: AsyncSession, listing_id: str, reporter_id: str, reason: str, details: str | None
) -> dict:
    await _get_listing_or_404(db, listing_id)
    rep = ListingReport(
        listing_id=listing_id, reporter_id=reporter_id, reason=reason, details=details
    )
    db.add(rep)
    await db.commit()
    await db.refresh(rep)
    return {"id": rep.id, "status": rep.status}

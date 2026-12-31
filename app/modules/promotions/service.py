from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import utcnow
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationAppError,
)
from app.modules.admin.service import record_audit
from app.modules.auth.models import User
from app.modules.listings.models import Listing
from app.modules.promotions.models import Coupon, ListingPromotion, PromotionPlan

DEFAULT_PLANS: tuple[dict[str, Any], ...] = (
    {
        "code": "boost_3d",
        "name_en": "Boost Ad (3 Days)",
        "name_bn": "বুস্ট বিজ্ঞাপন (৩ দিন)",
        "promo_type": "boost",
        "placement": "search",
        "price_bdt": 199.0,
        "duration_days": 3,
        "priority_rank": 10,
    },
    {
        "code": "top_7d",
        "name_en": "Top Ad (7 Days)",
        "name_bn": "টপ বিজ্ঞাপন (৭ দিন)",
        "promo_type": "top",
        "placement": "category",
        "price_bdt": 499.0,
        "duration_days": 7,
        "priority_rank": 20,
    },
    {
        "code": "featured_14d",
        "name_en": "Featured Ad (14 Days)",
        "name_bn": "ফিচার্ড বিজ্ঞাপন (১৪ দিন)",
        "promo_type": "featured",
        "placement": "homepage",
        "price_bdt": 999.0,
        "duration_days": 14,
        "priority_rank": 30,
    },
    {
        "code": "vip_30d",
        "name_en": "VIP Spotlight (30 Days)",
        "name_bn": "ভিআইপি স্পটলাইট (৩০ দিন)",
        "promo_type": "vip",
        "placement": "homepage",
        "price_bdt": 2499.0,
        "duration_days": 30,
        "priority_rank": 50,
    },
)


def _ser_plan(p: PromotionPlan) -> dict[str, Any]:
    return {
        "id": p.id,
        "code": p.code,
        "name_en": p.name_en,
        "name_bn": p.name_bn,
        "promo_type": p.promo_type,
        "placement": p.placement,
        "price_bdt": float(p.price_bdt),
        "duration_days": p.duration_days,
        "priority_rank": p.priority_rank,
        "is_active": p.is_active,
    }


def _ser_promo(r: ListingPromotion) -> dict[str, Any]:
    return {
        "id": r.id,
        "listing_id": r.listing_id,
        "user_id": r.user_id,
        "plan_id": r.plan_id,
        "coupon_code": r.coupon_code,
        "original_amount_bdt": float(r.original_amount_bdt),
        "discount_bdt": float(r.discount_bdt),
        "payable_amount_bdt": float(r.payable_amount_bdt),
        "badge_label": r.badge_label,
        "placement": r.placement,
        "auto_renew": r.auto_renew,
        "status": r.status,
        "payment_mode": r.payment_mode,
        "starts_at": r.starts_at.isoformat() if r.starts_at else None,
        "expires_at": r.expires_at.isoformat() if r.expires_at else None,
        "created_at": r.created_at.isoformat(),
    }


async def ensure_default_promotion_plans(db: AsyncSession) -> None:
    existing = {c for c in (await db.scalars(select(PromotionPlan.code))).all()}
    added = False
    for item in DEFAULT_PLANS:
        if item["code"] not in existing:
            db.add(PromotionPlan(**item))
            added = True
    if added:
        await db.commit()


async def list_plans(db: AsyncSession, *, include_inactive: bool = False) -> list[dict[str, Any]]:
    await ensure_default_promotion_plans(db)
    stmt = select(PromotionPlan)
    if not include_inactive:
        stmt = stmt.where(PromotionPlan.is_active.is_(True))
    rows = (await db.scalars(stmt.order_by(PromotionPlan.priority_rank.asc()))).all()
    return [_ser_plan(r) for r in rows]


async def create_plan_admin(
    db: AsyncSession, admin: User, payload: dict[str, Any]
) -> dict[str, Any]:
    code = payload["code"].strip().lower()
    existing = await db.scalar(select(PromotionPlan).where(PromotionPlan.code == code))
    if existing is not None:
        raise ConflictError("PLAN_EXISTS", f"Promotion plan '{code}' already exists.")
    plan = PromotionPlan(**{**payload, "code": code})
    db.add(plan)
    await db.flush()
    await record_audit(
        db,
        actor=admin,
        action="promotion_plan.create",
        resource_type="promotion_plan",
        resource_id=plan.id,
        after_state=_ser_plan(plan),
    )
    await db.commit()
    await db.refresh(plan)
    return _ser_plan(plan)


async def create_coupon_admin(
    db: AsyncSession, admin: User, payload: dict[str, Any]
) -> dict[str, Any]:
    code = payload["code"].strip().upper()
    existing = await db.scalar(select(Coupon).where(Coupon.code == code))
    if existing is not None:
        raise ConflictError("COUPON_EXISTS", f"Coupon '{code}' already exists.")
    if payload["discount_type"] == "percent" and payload["discount_value"] > 100:
        raise ValidationAppError("INVALID_DISCOUNT", "Percentage discount cannot exceed 100%.")
    exp_dt: datetime | None = None
    if payload.get("expires_at"):
        parsed = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
        exp_dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    coupon = Coupon(
        code=code,
        discount_type=payload["discount_type"],
        discount_value=payload["discount_value"],
        min_order_bdt=payload.get("min_order_bdt", 0),
        max_uses=payload.get("max_uses", 100),
        expires_at=exp_dt,
    )
    db.add(coupon)
    await db.flush()
    await record_audit(
        db,
        actor=admin,
        action="coupon.create",
        resource_type="coupon",
        resource_id=coupon.id,
        after_state={"code": coupon.code, "discount_type": coupon.discount_type},
    )
    await db.commit()
    await db.refresh(coupon)
    return {
        "id": coupon.id,
        "code": coupon.code,
        "discount_type": coupon.discount_type,
        "discount_value": float(coupon.discount_value),
        "max_uses": coupon.max_uses,
    }


def compute_coupon_discount(coupon: Coupon, amount_bdt: float) -> float:
    if not coupon.is_active:
        raise ValidationAppError("COUPON_INACTIVE", "Coupon is inactive.")
    now = utcnow()
    if coupon.expires_at is not None:
        exp = coupon.expires_at if coupon.expires_at.tzinfo else coupon.expires_at.replace(tzinfo=timezone.utc)
        if exp <= now:
            raise ValidationAppError("COUPON_EXPIRED", "Coupon has expired.")
    if coupon.used_count >= coupon.max_uses:
        raise ValidationAppError("COUPON_EXHAUSTED", "Coupon usage limit reached.")
    if amount_bdt < float(coupon.min_order_bdt):
        raise ValidationAppError(
            "COUPON_MIN_NOT_MET",
            f"Minimum order amount for this coupon is {float(coupon.min_order_bdt):.0f} BDT.",
        )
    if coupon.discount_type == "percent":
        discount = amount_bdt * (float(coupon.discount_value) / 100.0)
    else:
        discount = float(coupon.discount_value)
    return round(min(amount_bdt, discount), 2)


async def create_promotion_order(
    db: AsyncSession, user: User, payload: dict[str, Any]
) -> dict[str, Any]:
    await ensure_default_promotion_plans(db)
    listing = await db.scalar(
        select(Listing).where(Listing.id == payload["listing_id"], Listing.deleted_at.is_(None))
    )
    if listing is None:
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")
    if listing.seller_id != user.id:
        raise ForbiddenError("PERMISSION_DENIED", "You can only promote your own listings.")
    if listing.status not in ("active", "reserved"):
        raise ValidationAppError("LISTING_NOT_ACTIVE", "Only active listings can be promoted.")

    plan = await db.scalar(
        select(PromotionPlan).where(
            PromotionPlan.code == payload["plan_code"].strip().lower(),
            PromotionPlan.is_active.is_(True),
        )
    )
    if plan is None:
        raise NotFoundError("PLAN_NOT_FOUND", "Promotion plan not found.")

    original = float(plan.price_bdt)
    discount = 0.0
    coupon_code: str | None = None
    if payload.get("coupon_code"):
        cc = payload["coupon_code"].strip().upper()
        coupon = await db.scalar(select(Coupon).where(Coupon.code == cc))
        if coupon is None:
            raise NotFoundError("COUPON_NOT_FOUND", "Coupon code not found.")
        discount = compute_coupon_discount(coupon, original)
        coupon.used_count += 1
        coupon_code = cc

    promo = ListingPromotion(
        listing_id=listing.id,
        user_id=user.id,
        plan_id=plan.id,
        coupon_code=coupon_code,
        original_amount_bdt=original,
        discount_bdt=discount,
        payable_amount_bdt=round(max(0.0, original - discount), 2),
        badge_label=plan.promo_type,
        placement=plan.placement,
        auto_renew=bool(payload.get("auto_renew", False)),
        status="pending_payment",
        payment_mode="sandbox" if not get_settings().is_production else "merchant_pending",
    )
    db.add(promo)
    await db.commit()
    await db.refresh(promo)
    return _ser_promo(promo)


async def activate_promotion(
    db: AsyncSession,
    promo_id: str,
    *,
    actor: User,
    is_admin_override: bool = False,
) -> dict[str, Any]:
    """Activate a pending promotion.

    NEVER trusts client-only payment confirmation in production: non-admin sandbox
    activation is strictly blocked when `APP_ENV=production`.
    """
    promo = await db.get(ListingPromotion, promo_id)
    if promo is None:
        raise NotFoundError("PROMOTION_NOT_FOUND", "Promotion order not found.")
    if not is_admin_override:
        if get_settings().is_production:
            raise ForbiddenError(
                "SANDBOX_DISABLED",
                "Sandbox activation is disabled in production; verify payment via gateway webhook.",
            )
        if promo.user_id != actor.id:
            raise ForbiddenError("PERMISSION_DENIED", "You do not own this promotion order.")
    if promo.status != "pending_payment":
        raise ConflictError("INVALID_PROMO_STATUS", f"Promotion is already '{promo.status}'.")

    plan = await db.get(PromotionPlan, promo.plan_id)
    assert plan is not None
    now = utcnow()
    promo.status = "active"
    promo.starts_at = now
    promo.expires_at = now + timedelta(days=plan.duration_days)

    listing = await db.get(Listing, promo.listing_id)
    if listing is not None:
        # Transparently label promoted listings as sponsored (never misleading organic results)
        listing.is_sponsored = True

    if is_admin_override:
        await record_audit(
            db,
            actor=actor,
            action="promotion.activate",
            resource_type="listing_promotion",
            resource_id=promo.id,
            after_state={"status": "active", "listing_id": promo.listing_id},
        )
    await db.commit()
    await db.refresh(promo)
    return _ser_promo(promo)


async def cancel_promotion(db: AsyncSession, promo_id: str, user: User) -> dict[str, Any]:
    promo = await db.get(ListingPromotion, promo_id)
    if promo is None:
        raise NotFoundError("PROMOTION_NOT_FOUND", "Promotion not found.")
    if promo.user_id != user.id:
        raise ForbiddenError("PERMISSION_DENIED", "You do not own this promotion.")
    if promo.status in ("expired", "cancelled"):
        raise ConflictError("INVALID_PROMO_STATUS", f"Promotion is already '{promo.status}'.")
    promo.status = "cancelled"
    # Clear sponsored badge if no other active promotions remain on the listing
    other_active = await db.scalar(
        select(ListingPromotion.id).where(
            ListingPromotion.listing_id == promo.listing_id,
            ListingPromotion.id != promo.id,
            ListingPromotion.status == "active",
        )
    )
    if other_active is None:
        listing = await db.get(Listing, promo.listing_id)
        if listing is not None:
            listing.is_sponsored = False
    await db.commit()
    return _ser_promo(promo)


async def list_my_promotions(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(ListingPromotion)
            .where(ListingPromotion.user_id == user_id)
            .order_by(ListingPromotion.created_at.desc())
        )
    ).all()
    return [_ser_promo(r) for r in rows]


async def list_active_promotions_admin(db: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(ListingPromotion)
            .where(ListingPromotion.status == "active")
            .order_by(ListingPromotion.expires_at.asc())
        )
    ).all()
    return [_ser_promo(r) for r in rows]

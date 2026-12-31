from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin


class PromotionPlan(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "promotion_plans"

    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    name_en: Mapped[str] = mapped_column(String(120), nullable=False)
    name_bn: Mapped[str] = mapped_column(String(120), nullable=False)
    promo_type: Mapped[str] = mapped_column(
        String(30), nullable=False
    )  # featured | top | boost | sponsored | vip | urgent | highlighted
    placement: Mapped[str] = mapped_column(
        String(30), default="search", nullable=False
    )  # homepage | category | search | similar
    price_bdt: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    duration_days: Mapped[int] = mapped_column(Integer, nullable=False)
    priority_rank: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Coupon(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "coupons"
    __table_args__ = (
        CheckConstraint("discount_value > 0", name="coupon_discount_positive"),
    )

    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    discount_type: Mapped[str] = mapped_column(
        String(20), default="percent", nullable=False
    )  # percent | fixed
    discount_value: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    min_order_bdt: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)
    max_uses: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    used_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ListingPromotion(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "listing_promotions"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("promotion_plans.id", ondelete="RESTRICT"), nullable=False
    )
    coupon_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    original_amount_bdt: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    discount_bdt: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)
    payable_amount_bdt: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    badge_label: Mapped[str] = mapped_column(String(40), default="sponsored", nullable=False)
    placement: Mapped[str] = mapped_column(String(30), default="search", nullable=False)
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(
        String(25), default="pending_payment", nullable=False, index=True
    )  # pending_payment | active | expired | cancelled
    payment_mode: Mapped[str] = mapped_column(String(20), default="sandbox", nullable=False)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class PromotionCredit(Base, TimestampMixin):
    __tablename__ = "promotion_credits"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    balance_bdt: Mapped[float] = mapped_column(Numeric(12, 2), default=0, nullable=False)

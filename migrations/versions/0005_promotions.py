"""Add Promotions tables (promotion_plans, coupons, listing_promotions, promotion_credits).

Revision ID: 0005_promotions
Revises: 0004_business_stores
Create Date: 2026-12-31
"""

from alembic import op

from app.modules.promotions.models import (
    Coupon,
    ListingPromotion,
    PromotionCredit,
    PromotionPlan,
)

revision: str = "0005_promotions"
down_revision: str | None = "0004_business_stores"
branch_labels = None
depends_on = None

_MODELS = (
    PromotionPlan,
    Coupon,
    ListingPromotion,
    PromotionCredit,
)


def upgrade() -> None:
    bind = op.get_bind()
    for model in _MODELS:
        model.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for model in reversed(_MODELS):
        model.__table__.drop(bind=bind, checkfirst=True)

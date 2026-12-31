"""Add Business Stores tables (stores, branches, members, followers, reviews, leads).

Revision ID: 0004_business_stores
Revises: 0003_verticals_modules
Create Date: 2026-12-31
"""

from alembic import op

from app.modules.stores.models import (
    Store,
    StoreBranch,
    StoreFollower,
    StoreLead,
    StoreMember,
    StoreReview,
)

revision: str = "0004_business_stores"
down_revision: str | None = "0003_verticals_modules"
branch_labels = None
depends_on = None

_MODELS = (
    Store,
    StoreBranch,
    StoreMember,
    StoreFollower,
    StoreReview,
    StoreLead,
)


def upgrade() -> None:
    bind = op.get_bind()
    for model in _MODELS:
        model.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for model in reversed(_MODELS):
        model.__table__.drop(bind=bind, checkfirst=True)

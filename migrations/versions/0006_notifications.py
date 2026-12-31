"""Add Notifications tables (notifications, notification_delivery_logs).

Revision ID: 0006_notifications
Revises: 0005_promotions
Create Date: 2027-01-01
"""

from alembic import op

from app.modules.notifications.models import (
    Notification,
    NotificationDeliveryLog,
)

revision: str = "0006_notifications"
down_revision: str | None = "0005_promotions"
branch_labels = None
depends_on = None

_MODELS = (
    Notification,
    NotificationDeliveryLog,
)


def upgrade() -> None:
    bind = op.get_bind()
    for model in _MODELS:
        model.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for model in reversed(_MODELS):
        model.__table__.drop(bind=bind, checkfirst=True)

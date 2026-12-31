"""Add Jobs, Property, Vehicles, and Services vertical tables.

Revision ID: 0003_verticals_modules
Revises: 0002_pgvector_embeddings
Create Date: 2026-12-31
"""

from alembic import op

from app.modules.verticals.models import (
    CandidateProfile,
    JobApplication,
    JobDetails,
    PropertyDetails,
    PropertyVisitRequest,
    ServiceAppointment,
    ServiceDetails,
    VehicleDetails,
    VehicleInspectionRequest,
)

revision: str = "0003_verticals_modules"
down_revision: str | None = "0002_pgvector_embeddings"
branch_labels = None
depends_on = None

_MODELS = (
    JobDetails,
    CandidateProfile,
    JobApplication,
    PropertyDetails,
    PropertyVisitRequest,
    VehicleDetails,
    VehicleInspectionRequest,
    ServiceDetails,
    ServiceAppointment,
)


def upgrade() -> None:
    bind = op.get_bind()
    for model in _MODELS:
        model.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for model in reversed(_MODELS):
        model.__table__.drop(bind=bind, checkfirst=True)

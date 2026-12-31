"""Initial core schema (auth, users, locations, categories, media, listings, search).

Revision ID: 0001_initial_core
Revises:
Create Date: 2026-12-31
"""

from alembic import op

from app.core.database import Base
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.categories import models as _cat_models  # noqa: F401
from app.modules.listings import models as _listing_models  # noqa: F401
from app.modules.locations import models as _loc_models  # noqa: F401
from app.modules.media import models as _media_models  # noqa: F401
from app.modules.search import models as _search_models  # noqa: F401

revision: str = "0001_initial_core"
down_revision: str | None = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)

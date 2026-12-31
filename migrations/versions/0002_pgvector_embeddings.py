"""Add pgvector extension and dedicated embedding tables.

Revision ID: 0002_pgvector_embeddings
Revises: 0001_initial_core
Create Date: 2026-12-31
"""

from alembic import op
from sqlalchemy import text

from app.modules.embeddings.models import (
    EmbeddingJob,
    ListingImageEmbedding,
    ListingTextEmbedding,
    UserInterestEmbedding,
)

revision: str = "0002_pgvector_embeddings"
down_revision: str | None = "0001_initial_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        bind.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))

    for model in (
        ListingTextEmbedding,
        ListingImageEmbedding,
        UserInterestEmbedding,
        EmbeddingJob,
    ):
        model.__table__.create(bind=bind, checkfirst=True)

    if is_pg:
        # HNSW cosine indexes for fast approximate nearest-neighbor search in production PG17
        bind.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS idx_listing_text_emb_hnsw
                ON listing_text_embeddings
                USING hnsw (embedding vector_cosine_ops)
                """
            )
        )
        bind.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS idx_listing_img_emb_hnsw
                ON listing_image_embeddings
                USING hnsw (embedding vector_cosine_ops)
                """
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(text("DROP INDEX IF EXISTS idx_listing_img_emb_hnsw"))
        bind.execute(text("DROP INDEX IF EXISTS idx_listing_text_emb_hnsw"))

    for model in (
        EmbeddingJob,
        UserInterestEmbedding,
        ListingImageEmbedding,
        ListingTextEmbedding,
    ):
        model.__table__.drop(bind=bind, checkfirst=True)

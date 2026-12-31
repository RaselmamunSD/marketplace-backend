from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin

try:
    from pgvector.sqlalchemy import VECTOR as PG_VECTOR
except ImportError:  # pragma: no cover — fallback when pgvector pkg absent on SQLite dev
    PG_VECTOR = None

DEFAULT_TEXT_EMBEDDING_DIM = 1536
DEFAULT_IMAGE_EMBEDDING_DIM = 512


class PortableVector(TypeDecorator):
    """Uses official pgvector VECTOR(dim) on PostgreSQL and JSON float list on SQLite tests."""

    impl = JSON
    cache_ok = True

    def __init__(self, dim: int) -> None:
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql" and PG_VECTOR is not None:
            return dialect.type_descriptor(PG_VECTOR(self.dim))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, _dialect):
        if value is None:
            return None
        vec = [float(x) for x in value]
        if len(vec) != self.dim:
            raise ValueError(f"Vector dimension mismatch: expected {self.dim}, got {len(vec)}.")
        return vec

    def process_result_value(self, value, _dialect):
        if value is None:
            return None
        return [float(x) for x in value]


class ListingTextEmbedding(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "listing_text_embeddings"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    embedding: Mapped[list[float]] = mapped_column(
        PortableVector(DEFAULT_TEXT_EMBEDDING_DIM), nullable=False
    )
    embedding_provider: Mapped[str] = mapped_column(String(40), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False)
    model_version: Mapped[str] = mapped_column(String(40), default="v1", nullable=False)
    source_text_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    embedding_status: Mapped[str] = mapped_column(
        String(20), default="ready", nullable=False, index=True
    )  # ready | pending | failed


class ListingImageEmbedding(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "listing_image_embeddings"
    __table_args__ = (UniqueConstraint("image_id", name="uq_listing_img_emb_image"),)

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    image_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listing_images.id", ondelete="CASCADE"), nullable=False, index=True
    )
    embedding: Mapped[list[float]] = mapped_column(
        PortableVector(DEFAULT_IMAGE_EMBEDDING_DIM), nullable=False
    )
    embedding_provider: Mapped[str] = mapped_column(String(40), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False)
    model_version: Mapped[str] = mapped_column(String(40), default="v1", nullable=False)
    source_image_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    embedding_status: Mapped[str] = mapped_column(String(20), default="ready", nullable=False)


class UserInterestEmbedding(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "user_interest_embeddings"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    embedding: Mapped[list[float]] = mapped_column(
        PortableVector(DEFAULT_TEXT_EMBEDDING_DIM), nullable=False
    )
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False)
    model_version: Mapped[str] = mapped_column(String(40), default="v1", nullable=False)


class EmbeddingJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "embedding_jobs"

    entity_type: Mapped[str] = mapped_column(
        String(40), nullable=False, index=True
    )  # listing_text | listing_image | user_interest
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    job_status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False, index=True
    )  # pending | running | done | failed
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

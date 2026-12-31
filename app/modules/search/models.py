from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SavedSearch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "saved_searches"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    query_params: Mapped[dict] = mapped_column(JSON, nullable=False)


class SearchLog(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "search_logs"

    query: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    lang: Mapped[str] = mapped_column(String(5), default="en", nullable=False)
    results_count: Mapped[int] = mapped_column(default=0, nullable=False)

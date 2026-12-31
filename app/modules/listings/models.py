from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Listing(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "listings"
    __table_args__ = (
        CheckConstraint("price_bdt IS NULL OR price_bdt >= 0", name="price_non_negative"),
    )

    seller_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    slug: Mapped[str] = mapped_column(String(220), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    price_bdt: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True, index=True)
    price_type: Mapped[str] = mapped_column(
        String(20), default="negotiable", nullable=False
    )  # fixed | negotiable | contact
    condition: Mapped[str] = mapped_column(
        String(20), default="used", nullable=False, index=True
    )  # new | used | refurbished | na
    status: Mapped[str] = mapped_column(
        String(20), default="draft", nullable=False, index=True
    )
    brand: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    delivery_available: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    show_phone: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    contact_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    preferred_contact: Mapped[str] = mapped_column(String(10), default="both", nullable=False)

    is_sponsored: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    views_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    favorites_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    phone_reveals_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    attributes: Mapped[list["ListingAttribute"]] = relationship(
        back_populates="listing", lazy="selectin", cascade="all, delete-orphan"
    )
    images: Mapped[list["ListingImage"]] = relationship(
        back_populates="listing", lazy="selectin", cascade="all, delete-orphan"
    )
    location: Mapped["ListingLocation | None"] = relationship(
        back_populates="listing", uselist=False, lazy="selectin", cascade="all, delete-orphan"
    )


class ListingAttribute(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "listing_attributes"
    __table_args__ = (UniqueConstraint("listing_id", "attribute_code", name="uq_listing_attr"),)

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attribute_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("category_attributes.id", ondelete="CASCADE"), nullable=False
    )
    attribute_code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    value_json: Mapped[object] = mapped_column(JSON, nullable=False)
    value_text: Mapped[str] = mapped_column(String(255), nullable=False, index=True)

    listing: Mapped[Listing] = relationship(back_populates="attributes")


class ListingImage(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "listing_images"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    media_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("media_assets.id", ondelete="RESTRICT"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    thumb_url: Mapped[str] = mapped_column(String(500), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_cover: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    listing: Mapped[Listing] = relationship(back_populates="images")


class ListingLocation(Base):
    __tablename__ = "listing_locations"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), primary_key=True
    )
    division_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("divisions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    district_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("districts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    upazila_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("upazilas.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    area_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("areas.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    public_area_label: Mapped[str] = mapped_column(String(200), nullable=False)
    approx_lat: Mapped[float] = mapped_column(Float, nullable=False)
    approx_lon: Mapped[float] = mapped_column(Float, nullable=False)
    # Private seller coordinates — NEVER returned in public API responses
    exact_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    exact_lon: Mapped[float | None] = mapped_column(Float, nullable=True)

    listing: Mapped[Listing] = relationship(back_populates="location")


class ListingStatusHistory(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "listing_status_history"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class Favorite(Base, TimestampMixin):
    __tablename__ = "favorites"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), primary_key=True
    )


class ListingReport(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "listing_reports"

    listing_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reporter_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(String(80), nullable=False)
    details: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)

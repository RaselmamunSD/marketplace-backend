from sqlalchemy import (
    JSON,
    Boolean,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Category(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "categories"

    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    name_en: Mapped[str] = mapped_column(String(120), nullable=False)
    name_bn: Mapped[str] = mapped_column(String(120), nullable=False)
    icon: Mapped[str | None] = mapped_column(String(80), nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    free_ad_limit: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    default_expiry_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    min_images: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_images: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    allowed_conditions: Mapped[list] = mapped_column(
        JSON, default=lambda: ["new", "used", "refurbished"], nullable=False
    )
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_regulated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    translations: Mapped[list["CategoryTranslation"]] = relationship(
        back_populates="category", lazy="selectin", cascade="all, delete-orphan"
    )
    attributes: Mapped[list["CategoryAttribute"]] = relationship(
        back_populates="category", lazy="selectin", cascade="all, delete-orphan"
    )


class CategoryTranslation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "category_translations"
    __table_args__ = (UniqueConstraint("category_id", "lang", name="uq_cat_translation_lang"),)

    category_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("categories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lang: Mapped[str] = mapped_column(String(5), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)

    category: Mapped[Category] = relationship(back_populates="translations")


class CategoryAttribute(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "category_attributes"
    __table_args__ = (UniqueConstraint("category_id", "code", name="uq_cat_attr_code"),)

    category_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("categories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    label_en: Mapped[str] = mapped_column(String(120), nullable=False)
    label_bn: Mapped[str] = mapped_column(String(120), nullable=False)
    field_type: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # text|number|select|multiselect|boolean|date
    is_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_filterable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    validation_rules: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    category: Mapped[Category] = relationship(back_populates="attributes")
    options: Mapped[list["AttributeOption"]] = relationship(
        back_populates="attribute", lazy="selectin", cascade="all, delete-orphan"
    )


class AttributeOption(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "attribute_options"
    __table_args__ = (UniqueConstraint("attribute_id", "value", name="uq_attr_option_val"),)

    attribute_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("category_attributes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    value: Mapped[str] = mapped_column(String(100), nullable=False)
    label_en: Mapped[str] = mapped_column(String(120), nullable=False)
    label_bn: Mapped[str] = mapped_column(String(120), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    attribute: Mapped[CategoryAttribute] = relationship(back_populates="options")

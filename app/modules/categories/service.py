from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationAppError
from app.modules.categories.models import AttributeOption, Category, CategoryAttribute


def serialize_category(cat: Category, *, children: list[dict] | None = None) -> dict:
    data = {
        "id": cat.id,
        "parent_id": cat.parent_id,
        "slug": cat.slug,
        "name_en": cat.name_en,
        "name_bn": cat.name_bn,
        "icon": cat.icon,
        "image_url": cat.image_url,
        "sort_order": cat.sort_order,
        "free_ad_limit": cat.free_ad_limit,
        "default_expiry_days": cat.default_expiry_days,
        "min_images": cat.min_images,
        "max_images": cat.max_images,
        "allowed_conditions": cat.allowed_conditions,
        "requires_approval": cat.requires_approval,
        "is_active": cat.is_active,
        "is_regulated": cat.is_regulated,
    }
    if children is not None:
        data["children"] = children
    return data


def serialize_attribute(attr: CategoryAttribute) -> dict:
    return {
        "id": attr.id,
        "code": attr.code,
        "label_en": attr.label_en,
        "label_bn": attr.label_bn,
        "field_type": attr.field_type,
        "is_required": attr.is_required,
        "is_filterable": attr.is_filterable,
        "sort_order": attr.sort_order,
        "validation_rules": attr.validation_rules,
        "options": [
            {
                "value": o.value,
                "label_en": o.label_en,
                "label_bn": o.label_bn,
            }
            for o in sorted(attr.options, key=lambda x: x.sort_order)
        ],
    }


async def list_category_tree(db: AsyncSession, *, include_inactive: bool = False) -> list[dict]:
    settings = get_settings()
    stmt = select(Category).order_by(Category.sort_order, Category.name_en)
    if not include_inactive:
        stmt = stmt.where(Category.is_active.is_(True))
    rows = (await db.scalars(stmt)).all()
    if not include_inactive and not settings.feature_overseas_jobs:
        rows = [r for r in rows if not r.is_regulated]

    by_parent: dict[str | None, list[Category]] = {}
    for row in rows:
        by_parent.setdefault(row.parent_id, []).append(row)

    def build(parent_id: str | None) -> list[dict]:
        return [
            serialize_category(cat, children=build(cat.id)) for cat in by_parent.get(parent_id, [])
        ]

    return build(None)


async def get_category_by_slug(db: AsyncSession, slug: str) -> Category:
    cat = await db.scalar(select(Category).where(Category.slug == slug))
    if cat is None:
        raise NotFoundError("CATEGORY_NOT_FOUND", f"Category '{slug}' not found.")
    return cat


async def get_category_attributes(db: AsyncSession, slug: str) -> dict:
    cat = await get_category_by_slug(db, slug)
    attrs = list(cat.attributes)
    # Include parent category attributes if subcategory inherits them
    if cat.parent_id:
        parent = await db.get(Category, cat.parent_id)
        if parent:
            existing_codes = {a.code for a in attrs}
            attrs.extend(a for a in parent.attributes if a.code not in existing_codes)
    attrs.sort(key=lambda x: x.sort_order)
    return {
        "category": serialize_category(cat),
        "attributes": [serialize_attribute(a) for a in attrs],
    }


async def create_category(db: AsyncSession, payload: dict) -> dict:
    if await db.scalar(select(Category).where(Category.slug == payload["slug"])):
        raise ConflictError("CATEGORY_SLUG_EXISTS", "Category slug already exists.")
    if payload.get("parent_id") and await db.get(Category, payload["parent_id"]) is None:
        raise NotFoundError("PARENT_CATEGORY_NOT_FOUND", "Parent category does not exist.")
    cat = Category(**payload)
    db.add(cat)
    await db.commit()
    reloaded = await db.scalar(
        select(Category).where(Category.id == cat.id).execution_options(populate_existing=True)
    )
    assert reloaded is not None
    return serialize_category(reloaded)


async def update_category(db: AsyncSession, category_id: str, updates: dict) -> dict:
    cat = await db.get(Category, category_id)
    if cat is None:
        raise NotFoundError("CATEGORY_NOT_FOUND", "Category not found.")
    for k, v in updates.items():
        if v is not None:
            setattr(cat, k, v)
    await db.commit()
    await db.refresh(cat)
    return serialize_category(cat)


async def add_category_attribute(db: AsyncSession, category_id: str, payload: dict) -> dict:
    cat = await db.get(Category, category_id)
    if cat is None:
        raise NotFoundError("CATEGORY_NOT_FOUND", "Category not found.")
    options_data = payload.pop("options", [])
    existing = await db.scalar(
        select(CategoryAttribute).where(
            CategoryAttribute.category_id == category_id,
            CategoryAttribute.code == payload["code"],
        )
    )
    if existing is not None:
        raise ConflictError("ATTRIBUTE_EXISTS", "Attribute code already exists on this category.")
    attr = CategoryAttribute(category_id=category_id, **payload)
    db.add(attr)
    await db.flush()
    for opt in options_data:
        db.add(AttributeOption(attribute_id=attr.id, **opt))
    await db.commit()
    reloaded = await db.scalar(
        select(CategoryAttribute)
        .where(CategoryAttribute.id == attr.id)
        .execution_options(populate_existing=True)
    )
    assert reloaded is not None
    return serialize_attribute(reloaded)


async def validate_listing_attributes(
    db: AsyncSession, category: Category, submitted: dict
) -> list[tuple[CategoryAttribute, object]]:
    """Validate dynamic category attributes submitted with a listing."""
    attrs = list(category.attributes)
    if category.parent_id:
        parent = await db.get(Category, category.parent_id)
        if parent:
            existing_codes = {a.code for a in attrs}
            attrs.extend(a for a in parent.attributes if a.code not in existing_codes)

    errors: list[dict] = []
    validated: list[tuple[CategoryAttribute, object]] = []
    for attr in attrs:
        if attr.code not in submitted or submitted[attr.code] in (None, ""):
            if attr.is_required:
                errors.append({"field": f"attributes.{attr.code}", "issue": "Required attribute."})
            continue
        val = submitted[attr.code]
        if attr.field_type == "select":
            allowed = {o.value for o in attr.options}
            if allowed and str(val) not in allowed:
                errors.append(
                    {
                        "field": f"attributes.{attr.code}",
                        "issue": f"Must be one of: {sorted(allowed)}",
                    }
                )
        elif attr.field_type == "multiselect":
            if not isinstance(val, list):
                errors.append({"field": f"attributes.{attr.code}", "issue": "Must be a list."})
            else:
                allowed = {o.value for o in attr.options}
                if allowed and any(str(item) not in allowed for item in val):
                    errors.append(
                        {"field": f"attributes.{attr.code}", "issue": "Contains invalid option."}
                    )
        elif attr.field_type == "number":
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                errors.append({"field": f"attributes.{attr.code}", "issue": "Must be a number."})
        elif attr.field_type == "boolean":
            if not isinstance(val, bool):
                errors.append({"field": f"attributes.{attr.code}", "issue": "Must be a boolean."})
        validated.append((attr, val))

    if errors:
        raise ValidationAppError("INVALID_ATTRIBUTES", "Invalid category attributes.", details=errors)
    return validated

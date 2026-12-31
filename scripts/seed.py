"""Synthetic Bangladesh marketplace seed data (NO real personal data)."""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base, dispose_engine, get_engine, get_session_factory
from app.modules.auth.service import ensure_default_roles
from app.modules.categories.models import AttributeOption, Category, CategoryAttribute
from app.modules.locations.models import Area, District, Division, Upazila

BD_DIVISIONS = [
    ("dhaka", "Dhaka", "ঢাকা", 23.8103, 90.4125),
    ("chattogram", "Chattogram", "চট্টগ্রাম", 22.3569, 91.7832),
    ("rajshahi", "Rajshahi", "রাজশাহী", 24.3745, 88.6042),
    ("khulna", "Khulna", "খুলনা", 22.8456, 89.5403),
    ("sylhet", "Sylhet", "সিলেট", 24.8949, 91.8687),
    ("barishal", "Barishal", "বরিশাল", 22.7010, 90.3535),
    ("rangpur", "Rangpur", "রংপুর", 25.7439, 89.2752),
    ("mymensingh", "Mymensingh", "ময়মনসিংহ", 24.7471, 90.4203),
]

SEED_CATEGORIES = [
    ("mobiles", "Mobiles", "মোবাইল", "smartphone", 1, 5, False),
    ("electronics", "Electronics", "ইলেকট্রনিক্স", "laptop", 2, 5, False),
    ("vehicles", "Vehicles", "যানবাহন", "car", 3, 3, False),
    ("property", "Property", "প্রপার্টি", "home", 4, 3, False),
    ("home-living", "Home and Living", "ঘর ও আসবাবপত্র", "sofa", 5, 5, False),
    ("fashion-beauty", "Fashion and Beauty", "ফ্যাশন ও বিউটি", "shirt", 6, 10, False),
    ("jobs", "Jobs", "চাকরি", "briefcase", 7, 5, False),
    ("services", "Services", "সার্ভিস", "wrench", 8, 5, False),
    ("overseas-jobs", "Overseas Jobs", "বিদেশে চাকরি", "globe", 99, 0, True),
]


async def seed_all(db: AsyncSession) -> None:
    await ensure_default_roles(db)

    div_map: dict[str, Division] = {}
    for slug, name_en, name_bn, lat, lon in BD_DIVISIONS:
        div = await db.scalar(select(Division).where(Division.slug == slug))
        if div is None:
            div = Division(slug=slug, name_en=name_en, name_bn=name_bn, lat=lat, lon=lon)
            db.add(div)
            await db.flush()
        div_map[slug] = div

    dhaka_dist = await db.scalar(select(District).where(District.slug == "dhaka-district"))
    if dhaka_dist is None:
        dhaka_dist = District(
            division_id=div_map["dhaka"].id,
            slug="dhaka-district",
            name_en="Dhaka",
            name_bn="ঢাকা",
            lat=23.8103,
            lon=90.4125,
        )
        db.add(dhaka_dist)
        await db.flush()

    mirpur = await db.scalar(select(Upazila).where(Upazila.slug == "mirpur"))
    if mirpur is None:
        mirpur = Upazila(
            district_id=dhaka_dist.id,
            slug="mirpur",
            name_en="Mirpur",
            name_bn="মিরপুর",
            lat=23.8069,
            lon=90.3687,
        )
        db.add(mirpur)
        await db.flush()

    for slug, en, bn, lat, lon in [
        ("mirpur-10", "Mirpur 10", "মিরপুর ১০", 23.8069, 90.3687),
        ("dhanmondi", "Dhanmondi", "ধানমন্ডি", 23.7461, 90.3742),
        ("uttara-sector-7", "Uttara Sector 7", "উত্তরা সেক্টর ৭", 23.8728, 90.3984),
    ]:
        if await db.scalar(select(Area).where(Area.slug == slug)) is None:
            db.add(Area(upazila_id=mirpur.id, slug=slug, name_en=en, name_bn=bn, lat=lat, lon=lon))

    cat_map: dict[str, Category] = {}
    for slug, name_en, name_bn, icon, order, limit, regulated in SEED_CATEGORIES:
        cat = await db.scalar(select(Category).where(Category.slug == slug))
        if cat is None:
            cat = Category(
                slug=slug,
                name_en=name_en,
                name_bn=name_bn,
                icon=icon,
                sort_order=order,
                free_ad_limit=limit,
                is_regulated=regulated,
                requires_approval=regulated,
            )
            db.add(cat)
            await db.flush()
        cat_map[slug] = cat

    # Seed subcategories & sample dynamic attributes for Mobiles
    if await db.scalar(select(Category).where(Category.slug == "smartphones")) is None:
        db.add(
            Category(
                parent_id=cat_map["mobiles"].id,
                slug="smartphones",
                name_en="Smartphones",
                name_bn="স্মার্টফোন",
                icon="smartphone",
                sort_order=1,
            )
        )
    if (
        await db.scalar(
            select(CategoryAttribute).where(
                CategoryAttribute.category_id == cat_map["mobiles"].id,
                CategoryAttribute.code == "storage_gb",
            )
        )
        is None
    ):
        attr = CategoryAttribute(
            category_id=cat_map["mobiles"].id,
            code="storage_gb",
            label_en="Storage",
            label_bn="স্টোরেজ",
            field_type="select",
            is_required=False,
            is_filterable=True,
            sort_order=1,
        )
        db.add(attr)
        await db.flush()
        for idx, val in enumerate(["64", "128", "256", "512"]):
            db.add(
                AttributeOption(
                    attribute_id=attr.id,
                    value=val,
                    label_en=f"{val} GB",
                    label_bn=f"{val} জিবি",
                    sort_order=idx,
                )
            )
    await db.commit()


async def main() -> None:
    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with get_session_factory()() as db:
        await seed_all(db)
    await dispose_engine()
    print("Seed completed successfully (synthetic BD marketplace data).")


if __name__ == "__main__":
    asyncio.run(main())

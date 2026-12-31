import math

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.modules.locations.models import Area, District, Division, Upazila


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _serialize_loc(row) -> dict:
    return {
        "id": row.id,
        "slug": row.slug,
        "name_en": row.name_en,
        "name_bn": row.name_bn,
        "lat": row.lat,
        "lon": row.lon,
    }


async def list_divisions(db: AsyncSession) -> list[dict]:
    rows = (await db.scalars(select(Division).order_by(Division.name_en))).all()
    return [_serialize_loc(r) for r in rows]


async def list_districts(db: AsyncSession, division_id: str) -> list[dict]:
    rows = (
        await db.scalars(
            select(District).where(District.division_id == division_id).order_by(District.name_en)
        )
    ).all()
    return [_serialize_loc(r) for r in rows]


async def list_districts_summary(db: AsyncSession) -> list[dict]:
    """Return all districts alphabetically with real active listing counts."""
    from app.modules.listings.models import Listing, ListingLocation

    counts_rows = (
        await db.execute(
            select(ListingLocation.district_id, func.count(Listing.id))
            .join(Listing, Listing.id == ListingLocation.listing_id)
            .where(Listing.deleted_at.is_(None), Listing.status == "active")
            .group_by(ListingLocation.district_id)
        )
    ).all()
    counts = {str(did): int(cnt) for did, cnt in counts_rows}

    districts = (await db.scalars(select(District).order_by(District.name_en))).all()
    return [
        {
            **_serialize_loc(d),
            "division_id": d.division_id,
            "ads_count": counts.get(d.id, 0),
        }
        for d in districts
    ]


async def list_upazilas(db: AsyncSession, district_id: str) -> list[dict]:
    rows = (
        await db.scalars(
            select(Upazila).where(Upazila.district_id == district_id).order_by(Upazila.name_en)
        )
    ).all()
    return [_serialize_loc(r) for r in rows]


async def list_areas(db: AsyncSession, upazila_id: str) -> list[dict]:
    rows = (
        await db.scalars(select(Area).where(Area.upazila_id == upazila_id).order_by(Area.name_en))
    ).all()
    return [_serialize_loc(r) for r in rows]


async def resolve_nearest_area(db: AsyncSession, lat: float, lon: float) -> dict:
    areas = (await db.scalars(select(Area))).all()
    if not areas:
        raise NotFoundError("LOCATION_NOT_FOUND", "No areas configured.")
    nearest = min(areas, key=lambda a: haversine_km(lat, lon, a.lat, a.lon))
    distance_km = round(haversine_km(lat, lon, nearest.lat, nearest.lon), 2)
    upazila = await db.get(Upazila, nearest.upazila_id)
    district = await db.get(District, upazila.district_id) if upazila else None
    division = await db.get(Division, district.division_id) if district else None
    return {
        "area": _serialize_loc(nearest),
        "upazila": _serialize_loc(upazila) if upazila else None,
        "district": _serialize_loc(district) if district else None,
        "division": _serialize_loc(division) if division else None,
        "distance_km": distance_km,
    }


async def get_area_hierarchy(db: AsyncSession, area_id: str) -> dict:
    area = await db.get(Area, area_id)
    if area is None:
        raise NotFoundError("AREA_NOT_FOUND", "Selected area does not exist.")
    upazila = await db.get(Upazila, area.upazila_id)
    district = await db.get(District, upazila.district_id) if upazila else None
    division = await db.get(Division, district.division_id) if district else None
    return {
        "area": area,
        "upazila": upazila,
        "district": district,
        "division": division,
    }

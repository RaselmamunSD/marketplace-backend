from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.responses import envelope
from app.modules.locations.service import (
    list_areas,
    list_districts,
    list_districts_summary,
    list_divisions,
    list_upazilas,
    resolve_nearest_area,
)

router = APIRouter(prefix="/locations", tags=["Locations"])


@router.get("/divisions")
async def get_divisions(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    return envelope(await list_divisions(db), request=request)


@router.get("/districts-summary")
async def get_districts_summary(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    return envelope(await list_districts_summary(db), request=request)


@router.get("/divisions/{division_id}/districts")
async def get_districts(
    division_id: str, request: Request, db: AsyncSession = Depends(get_db)
) -> dict:
    return envelope(await list_districts(db, division_id), request=request)


@router.get("/districts/{district_id}/upazilas")
async def get_upazilas(
    district_id: str, request: Request, db: AsyncSession = Depends(get_db)
) -> dict:
    return envelope(await list_upazilas(db, district_id), request=request)


@router.get("/upazilas/{upazila_id}/areas")
async def get_areas(
    upazila_id: str, request: Request, db: AsyncSession = Depends(get_db)
) -> dict:
    return envelope(await list_areas(db, upazila_id), request=request)


@router.get("/resolve")
async def resolve_location(
    request: Request,
    lat: float = Query(ge=-90, le=90),
    lon: float = Query(ge=-180, le=180),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await resolve_nearest_area(db, lat, lon), request=request)

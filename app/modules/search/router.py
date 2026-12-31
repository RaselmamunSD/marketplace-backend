from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.search.service import (
    create_saved_search,
    delete_saved_search,
    execute_search,
    get_search_adapter,
    get_trending_queries,
    list_saved_searches,
)

router = APIRouter(prefix="/search", tags=["Search"])


class SavedSearchRequest(BaseModel):
    label: str = Field(min_length=2, max_length=120)
    query_params: dict = Field(default_factory=dict)


@router.get("")
async def search_listings(
    request: Request,
    q: str | None = None,
    lang: str = Query(default="en", pattern="^(bn|en)$"),
    category_id: str | None = None,
    division_id: str | None = None,
    district_id: str | None = None,
    area_id: str | None = None,
    condition: str | None = None,
    brand: str | None = None,
    min_price: float | None = Query(default=None, ge=0),
    max_price: float | None = Query(default=None, ge=0),
    delivery: bool | None = None,
    lat: float | None = Query(default=None, ge=-90, le=90),
    lon: float | None = Query(default=None, ge=-180, le=180),
    radius_km: float | None = Query(default=None, gt=0, le=500),
    sort: str = Query(
        default="relevance",
        pattern="^(relevance|newest|oldest|price_asc|price_desc|nearest|views)$",
    ),
    mode: str = Query(default="keyword", pattern="^(keyword|hybrid|semantic)$"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict:
    # Collect dynamic attribute filters: ?attr_storage_gb=256
    attrs = {
        k[5:]: v
        for k, v in request.query_params.items()
        if k.startswith("attr_") and v
    }
    params = {
        "q": q,
        "lang": lang,
        "category_id": category_id,
        "division_id": division_id,
        "district_id": district_id,
        "area_id": area_id,
        "condition": condition,
        "brand": brand,
        "min_price": min_price,
        "max_price": max_price,
        "delivery": delivery,
        "lat": lat,
        "lon": lon,
        "radius_km": radius_km,
        "attrs": attrs,
        "sort": sort,
        "page": page,
        "limit": limit,
    }
    if mode in ("hybrid", "semantic") and q and sort == "relevance" and not attrs and not brand and delivery is None and lat is None:
        from app.modules.embeddings.service import hybrid_search

        items, total, extra_meta = await hybrid_search(db, params=params, mode=mode)
        return envelope(
            items,
            request=request,
            meta={"page": page, "limit": limit, "total": total, **extra_meta},
        )
    items, total = await execute_search(db, params)
    return envelope(items, request=request, meta={"page": page, "limit": limit, "total": total, "mode": "keyword"})


@router.get("/autocomplete")
async def search_autocomplete(
    request: Request,
    q: str = Query(min_length=1, max_length=100),
    limit: int = Query(default=8, ge=1, le=20),
) -> dict:
    suggestions = await get_search_adapter().autocomplete(q, limit=limit)
    return envelope(suggestions, request=request)


@router.get("/trending")
async def search_trending(
    request: Request,
    limit: int = Query(default=10, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_trending_queries(db, limit=limit), request=request)


@router.get("/saved")
async def get_saved(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_saved_searches(db, user.id), request=request)


@router.post("/saved", status_code=201)
async def save_search(
    payload: SavedSearchRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await create_saved_search(db, user.id, payload.label, payload.query_params),
        request=request,
    )


@router.delete("/saved/{saved_id}")
async def remove_saved(
    saved_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await delete_saved_search(db, user.id, saved_id), request=request)

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.rate_limit import rate_limiter
from app.core.responses import envelope
from app.modules.admin.service import record_audit
from app.modules.auth.dependencies import get_optional_user, require_permission
from app.modules.auth.models import User
from app.modules.embeddings.schemas import ReindexRequest, SemanticSearchRequest
from app.modules.embeddings.service import (
    get_embedding_metrics,
    get_nearby_recommendations,
    get_personalized_recommendations,
    get_similar_listings,
    get_trending_recommendations,
    hybrid_search,
    list_embedding_jobs,
    reindex_embeddings,
    search_by_image,
    set_embeddings_paused,
)

router = APIRouter(tags=["AI Search & Embeddings"])


class PauseToggleRequest(BaseModel):
    paused: bool


@router.post("/search/semantic")
async def semantic_search_endpoint(
    payload: SemanticSearchRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    ip = request.client.host if request.client else "unknown"
    rate_limiter.check(f"semantic_search:{ip}", limit=40, window_seconds=60)
    params = {
        "q": payload.query,
        "category_id": payload.category_id,
        "division_id": payload.division_id,
        "district_id": payload.district_id,
        "area_id": payload.area_id,
        "condition": payload.condition,
        "min_price": payload.min_price,
        "max_price": payload.max_price,
        "page": 1,
        "limit": payload.limit,
    }
    items, total, meta = await hybrid_search(db, params=params, mode=payload.mode)
    return envelope(items, request=request, meta={"total": total, **meta})


@router.post("/search/image")
async def image_search_endpoint(
    request: Request,
    file: UploadFile = File(...),
    category_id: str | None = Form(default=None),
    limit: int = Form(default=12, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
) -> dict:
    ip = request.client.host if request.client else "unknown"
    rate_limiter.check(f"image_search:{ip}", limit=15, window_seconds=60)
    raw = await file.read()
    items, meta = await search_by_image(db, raw_bytes=raw, category_id=category_id, limit=limit)
    return envelope(items, request=request, meta={"total": len(items), **meta})


@router.get("/listings/{listing_id}/similar")
async def similar_listings_endpoint(
    listing_id: str,
    request: Request,
    limit: int = Query(default=8, ge=1, le=24),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items = await get_similar_listings(db, listing_id, limit=limit)
    return envelope(items, request=request, meta={"total": len(items)})


@router.get("/recommendations/personalized")
async def personalized_recs_endpoint(
    request: Request,
    limit: int = Query(default=12, ge=1, le=30),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items, meta = await get_personalized_recommendations(
        db, user_id=user.id if user else None, limit=limit
    )
    return envelope(items, request=request, meta={"total": len(items), **meta})


@router.get("/recommendations/trending")
async def trending_recs_endpoint(
    request: Request,
    limit: int = Query(default=12, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items = await get_trending_recommendations(db, limit=limit)
    return envelope(items, request=request, meta={"total": len(items)})


@router.get("/recommendations/nearby")
async def nearby_recs_endpoint(
    request: Request,
    district_id: str | None = None,
    division_id: str | None = None,
    limit: int = Query(default=12, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items = await get_nearby_recommendations(
        db, district_id=district_id, division_id=division_id, limit=limit
    )
    return envelope(items, request=request, meta={"total": len(items)})


@router.post("/admin/embeddings/reindex")
async def admin_reindex_endpoint(
    payload: ReindexRequest,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    res = await reindex_embeddings(
        db,
        actor=admin,
        category_id=payload.category_id,
        retry_failed_only=payload.retry_failed_only,
    )
    return envelope(res, request=request)


@router.post("/admin/embeddings/pause")
async def admin_pause_endpoint(
    payload: PauseToggleRequest,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    state = set_embeddings_paused(payload.paused)
    await record_audit(
        db,
        actor=admin,
        action="embeddings.pause_toggle",
        resource_type="embeddings",
        resource_id="pipeline",
        after_state={"paused": state},
    )
    await db.commit()
    return envelope({"paused": state}, request=request)


@router.get("/admin/embeddings/jobs")
async def admin_embedding_jobs_endpoint(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_permission("audit:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_embedding_jobs(db, limit=limit), request=request)


@router.get("/admin/embeddings/metrics")
async def admin_embedding_metrics_endpoint(
    request: Request,
    _admin: User = Depends(require_permission("audit:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_embedding_metrics(db), request=request)

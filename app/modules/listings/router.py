from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.rate_limit import rate_limiter
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user, get_optional_user, require_permission
from app.modules.auth.models import User
from app.modules.listings.schemas import (
    ListingCreateRequest,
    ListingUpdateRequest,
    ModerationDecisionRequest,
    ReportListingRequest,
)
from app.modules.listings.service import (
    add_favorite,
    create_listing,
    delete_listing,
    duplicate_listing,
    get_listing_detail,
    list_favorites,
    list_my_listings,
    list_public_listings,
    publish_listing,
    remove_favorite,
    report_listing,
    reveal_phone,
    transition_listing_status,
    update_listing,
)

router = APIRouter(tags=["Listings"])


@router.get("/listings")
async def browse_listings(
    request: Request,
    category_id: str | None = None,
    since_hours: int | None = Query(default=None, ge=1, le=720),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items, total = await list_public_listings(
        db, category_id=category_id, since_hours=since_hours, page=page, limit=limit
    )
    return envelope(items, request=request, meta={"page": page, "limit": limit, "total": total})


@router.get("/listings/me")
async def my_listings(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_my_listings(db, user.id), request=request)


@router.post("/listings", status_code=201)
async def create_ad(
    payload: ListingCreateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await create_listing(db, user, payload.model_dump()), request=request)


@router.get("/listings/{slug_or_id}")
async def read_listing(
    slug_or_id: str,
    request: Request,
    viewer: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_listing_detail(db, slug_or_id, viewer=viewer), request=request)


@router.patch("/listings/{listing_id}")
async def patch_listing(
    listing_id: str,
    payload: ListingUpdateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_listing(db, listing_id, user, payload.model_dump(exclude_unset=True)),
        request=request,
    )


@router.delete("/listings/{listing_id}")
async def remove_listing(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await delete_listing(db, listing_id, user), request=request)


@router.post("/listings/{listing_id}/publish")
async def publish_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await publish_listing(db, listing_id, user), request=request)


@router.post("/listings/{listing_id}/pause")
async def pause_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await transition_listing_status(db, listing_id, "paused", actor=user), request=request
    )


@router.post("/listings/{listing_id}/resume")
async def resume_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await transition_listing_status(db, listing_id, "active", actor=user), request=request
    )


@router.post("/listings/{listing_id}/reserve")
async def reserve_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await transition_listing_status(db, listing_id, "reserved", actor=user), request=request
    )


@router.post("/listings/{listing_id}/sold")
async def mark_sold(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await transition_listing_status(db, listing_id, "sold", actor=user), request=request
    )


@router.post("/listings/{listing_id}/renew")
async def renew_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await publish_listing(db, listing_id, user), request=request)


@router.post("/listings/{listing_id}/duplicate", status_code=201)
async def duplicate_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await duplicate_listing(db, listing_id, user), request=request)


@router.post("/listings/{listing_id}/approve")
async def approve_ad(
    listing_id: str,
    payload: ModerationDecisionRequest,
    request: Request,
    mod: User = Depends(require_permission("moderation:approve")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await transition_listing_status(
            db,
            listing_id,
            "active",
            actor=mod,
            require_owner=False,
            reason_code=payload.reason_code,
            note=payload.note,
        ),
        request=request,
    )


@router.post("/listings/{listing_id}/reject")
async def reject_ad(
    listing_id: str,
    payload: ModerationDecisionRequest,
    request: Request,
    mod: User = Depends(require_permission("moderation:reject")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await transition_listing_status(
            db,
            listing_id,
            "rejected",
            actor=mod,
            require_owner=False,
            reason_code=payload.reason_code,
            note=payload.note,
        ),
        request=request,
    )


@router.get("/listings/{listing_id}/phone")
async def get_listing_phone(
    listing_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    ip = request.client.host if request.client else "unknown"
    rate_limiter.check(f"phone_reveal:{ip}", limit=30, window_seconds=300)
    return envelope(await reveal_phone(db, listing_id), request=request)


@router.post("/listings/{listing_id}/report", status_code=201)
async def file_report(
    listing_id: str,
    payload: ReportListingRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await report_listing(db, listing_id, user.id, payload.reason, payload.details),
        request=request,
    )


@router.get("/favorites")
async def get_favorites(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_favorites(db, user.id), request=request)


@router.post("/favorites/{listing_id}")
async def favorite_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await add_favorite(db, user.id, listing_id), request=request)


@router.delete("/favorites/{listing_id}")
async def unfavorite_ad(
    listing_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await remove_favorite(db, user.id, listing_id), request=request)

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.responses import envelope
from app.modules.auth.dependencies import (
    get_current_user,
    get_optional_user,
    require_permission,
)
from app.modules.auth.models import User
from app.modules.stores.schemas import (
    StoreBranchCreate,
    StoreCreateRequest,
    StoreLeadCreate,
    StoreLeadUpdate,
    StoreMemberAdd,
    StoreReviewCreate,
    StoreReviewReply,
    StoreUpdateRequest,
    StoreVerificationDecision,
)
from app.modules.stores.service import (
    add_branch,
    add_member,
    create_lead,
    create_store,
    follow_store,
    get_store_analytics,
    get_storefront_detail,
    list_leads,
    list_members,
    list_my_stores,
    list_reviews,
    list_stores,
    reply_to_review,
    submit_review,
    unfollow_store,
    update_lead,
    update_store,
    verify_store_admin,
)

router = APIRouter(tags=["Business Stores"])


@router.get("/stores")
async def browse_stores(
    request: Request,
    q: str | None = None,
    business_type: str | None = None,
    verified_only: bool = False,
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await list_stores(
            db, q=q, business_type=business_type, verified_only=verified_only, limit=limit
        ),
        request=request,
    )


@router.post("/stores", status_code=201)
async def create_new_store(
    payload: StoreCreateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await create_store(db, user, payload.model_dump()), request=request)


@router.get("/stores/me")
async def get_my_stores(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_my_stores(db, user.id), request=request)


@router.get("/stores/{slug_or_id}")
async def read_storefront(
    slug_or_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_storefront_detail(db, slug_or_id), request=request)


@router.patch("/stores/{store_id}")
async def patch_store(
    store_id: str,
    payload: StoreUpdateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_store(db, store_id, user, payload.model_dump(exclude_unset=True)),
        request=request,
    )


@router.post("/stores/{store_id}/branches", status_code=201)
async def create_branch(
    store_id: str,
    payload: StoreBranchCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await add_branch(db, store_id, user, payload.model_dump()), request=request)


@router.get("/stores/{store_id}/members")
async def get_store_members(
    store_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_members(db, store_id, user), request=request)


@router.post("/stores/{store_id}/members", status_code=201)
async def add_store_member(
    store_id: str,
    payload: StoreMemberAdd,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await add_member(db, store_id, user, payload.model_dump()), request=request)


@router.post("/stores/{store_id}/follow")
async def follow(
    store_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await follow_store(db, store_id, user.id), request=request)


@router.delete("/stores/{store_id}/follow")
async def unfollow(
    store_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await unfollow_store(db, store_id, user.id), request=request)


@router.get("/stores/{store_id}/reviews")
async def get_store_reviews(
    store_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_reviews(db, store_id), request=request)


@router.post("/stores/{store_id}/reviews", status_code=201)
async def post_store_review(
    store_id: str,
    payload: StoreReviewCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await submit_review(db, store_id, user, payload.model_dump()), request=request)


@router.post("/stores/{store_id}/reviews/{review_id}/reply")
async def post_review_reply(
    store_id: str,
    review_id: str,
    payload: StoreReviewReply,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await reply_to_review(db, store_id, review_id, user, payload.owner_reply),
        request=request,
    )


@router.post("/stores/{store_id}/leads", status_code=201)
async def post_store_lead(
    store_id: str,
    payload: StoreLeadCreate,
    request: Request,
    buyer: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await create_lead(db, store_id, buyer, payload.model_dump()), request=request)


@router.get("/stores/{store_id}/leads")
async def get_store_leads(
    store_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_leads(db, store_id, user), request=request)


@router.patch("/stores/{store_id}/leads/{lead_id}")
async def patch_store_lead(
    store_id: str,
    lead_id: str,
    payload: StoreLeadUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_lead(db, store_id, lead_id, user, payload.model_dump(exclude_unset=True)),
        request=request,
    )


@router.get("/stores/{store_id}/analytics")
async def store_analytics(
    store_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_store_analytics(db, store_id, user), request=request)


@router.post("/admin/stores/{store_id}/verify")
async def admin_verify_store(
    store_id: str,
    payload: StoreVerificationDecision,
    request: Request,
    admin: User = Depends(require_permission("moderation:approve")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await verify_store_admin(db, store_id, admin, payload.status, payload.note),
        request=request,
    )

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user, require_permission
from app.modules.auth.models import User
from app.modules.promotions.schemas import (
    CouponCreate,
    CreatePromotionOrderRequest,
    PromotionPlanCreate,
)
from app.modules.promotions.service import (
    activate_promotion,
    cancel_promotion,
    create_coupon_admin,
    create_plan_admin,
    create_promotion_order,
    list_active_promotions_admin,
    list_my_promotions,
    list_plans,
)

router = APIRouter(tags=["Promotions"])


@router.get("/promotions/plans")
async def get_promotion_plans(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    return envelope(await list_plans(db), request=request)


@router.get("/promotions/me")
async def get_my_promotions(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_my_promotions(db, user.id), request=request)


@router.post("/promotions", status_code=201)
async def create_promotion(
    payload: CreatePromotionOrderRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await create_promotion_order(db, user, payload.model_dump()), request=request)


@router.post("/promotions/{promo_id}/activate-sandbox")
async def activate_promotion_sandbox(
    promo_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await activate_promotion(db, promo_id, actor=user, is_admin_override=False),
        request=request,
    )


@router.post("/promotions/{promo_id}/cancel")
async def cancel_my_promotion(
    promo_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await cancel_promotion(db, promo_id, user), request=request)


@router.post("/admin/promotions/plans", status_code=201)
async def admin_create_plan(
    payload: PromotionPlanCreate,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await create_plan_admin(db, admin, payload.model_dump()), request=request)


@router.post("/admin/promotions/coupons", status_code=201)
async def admin_create_coupon(
    payload: CouponCreate,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await create_coupon_admin(db, admin, payload.model_dump()), request=request)


@router.post("/admin/promotions/{promo_id}/activate")
async def admin_activate_promotion(
    promo_id: str,
    request: Request,
    admin: User = Depends(require_permission("users:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await activate_promotion(db, promo_id, actor=admin, is_admin_override=True),
        request=request,
    )


@router.get("/admin/promotions/active")
async def admin_list_active_promotions(
    request: Request,
    _admin: User = Depends(require_permission("audit:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_active_promotions_admin(db), request=request)

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import rate_limiter
from app.core.responses import envelope
from app.modules.ai.schemas import (
    AdGeneratorRequest,
    ImageAnalysisRequest,
    PriceSuggestionRequest,
    SearchAssistantRequest,
    SupportChatRequest,
)
from app.modules.ai.service import (
    analyze_image_quality,
    evaluate_fraud_signals,
    generate_ad_draft,
    get_ai_usage_summary,
    get_recommendations,
    natural_language_search,
    suggest_price_range,
    support_chatbot_reply,
)
from app.modules.auth.dependencies import get_current_user, get_optional_user, require_permission
from app.modules.auth.models import User

router = APIRouter(tags=["AI Features"])


@router.post("/ai/ad-generator")
async def ai_ad_generator(
    payload: AdGeneratorRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(
        f"ai:{user.id}", limit=get_settings().ai_user_rate_limit_per_min, window_seconds=60
    )
    data = await generate_ad_draft(
        db,
        user_id=user.id,
        hints=payload.hints,
        lang=payload.lang,
        media_ids=payload.media_ids,
    )
    return envelope(data, request=request)


@router.post("/ai/image-analysis")
async def ai_image_analysis(
    payload: ImageAnalysisRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await analyze_image_quality(db, user_id=user.id, media_id=payload.media_id),
        request=request,
    )


@router.post("/ai/price-suggestion")
async def ai_price_suggestion(
    payload: PriceSuggestionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await suggest_price_range(
        db,
        category_id=payload.category_id,
        brand=payload.brand,
        condition=payload.condition,
        district_id=payload.district_id,
    )
    return envelope(data, request=request)


@router.post("/ai/fraud-check/{listing_id}")
async def ai_fraud_check(
    listing_id: str,
    request: Request,
    _staff: User = Depends(require_permission("moderation:approve")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await evaluate_fraud_signals(db, listing_id=listing_id), request=request)


@router.get("/ai/recommendations")
async def ai_recommendations(
    request: Request,
    listing_id: str | None = None,
    limit: int = Query(default=8, ge=1, le=24),
    viewer: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await get_recommendations(
        db,
        listing_id=listing_id,
        user_id=viewer.id if viewer else None,
        limit=limit,
    )
    return envelope(data, request=request)


@router.post("/ai/search-assistant")
async def ai_search_assistant(
    payload: SearchAssistantRequest,
    request: Request,
    viewer: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await natural_language_search(
        db,
        user_id=viewer.id if viewer else None,
        query=payload.query,
        lang=payload.lang,
        execute=payload.execute,
    )
    return envelope(data, request=request)


@router.post("/ai/support-chat")
async def ai_support_chat(
    payload: SupportChatRequest,
    request: Request,
    viewer: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    key = viewer.id if viewer else (request.client.host if request.client else "anon")
    rate_limiter.check(f"ai_support:{key}", limit=30, window_seconds=60)
    data = await support_chatbot_reply(
        db,
        user_id=viewer.id if viewer else None,
        message=payload.message,
        lang=payload.lang,
    )
    return envelope(data, request=request)


@router.get("/admin/ai-usage")
async def admin_ai_usage(
    request: Request,
    _admin: User = Depends(require_permission("audit:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_ai_usage_summary(db), request=request)

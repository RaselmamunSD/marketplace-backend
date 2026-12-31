from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.users.schemas import (
    ConsentsUpdateRequest,
    PreferencesUpdateRequest,
    ProfileUpdateRequest,
)
from app.modules.users.service import (
    delete_account,
    follow_seller,
    get_consents,
    get_me,
    get_public_profile,
    unfollow_seller,
    update_me,
    update_preferences,
    upsert_consents,
)

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me")
async def read_me(request: Request, user: User = Depends(get_current_user)) -> dict:
    return envelope(await get_me(user), request=request)


@router.patch("/me")
async def patch_me(
    payload: ProfileUpdateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_me(db, user, payload.model_dump(exclude_unset=True)), request=request
    )


@router.delete("/me")
async def remove_me(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await delete_account(db, user), request=request)


@router.get("/me/preferences")
async def read_preferences(request: Request, user: User = Depends(get_current_user)) -> dict:
    profile = user.profile
    return envelope(
        {
            "notification_prefs": profile.notification_prefs if profile else {},
            "privacy_settings": profile.privacy_settings if profile else {},
        },
        request=request,
    )


@router.patch("/me/preferences")
async def patch_preferences(
    payload: PreferencesUpdateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_preferences(
            db,
            user,
            notification_prefs=payload.notification_prefs,
            privacy_settings=payload.privacy_settings,
        ),
        request=request,
    )


@router.get("/me/consents")
async def read_consents(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_consents(db, user.id), request=request)


@router.put("/me/consents")
async def put_consents(
    payload: ConsentsUpdateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await upsert_consents(db, user.id, [c.model_dump() for c in payload.consents])
    return envelope(data, request=request)


@router.get("/{user_id}/public")
async def read_public_profile(
    user_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_public_profile(db, user_id), request=request)


@router.post("/{user_id}/follow")
async def follow_user(
    user_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await follow_seller(db, user.id, user_id), request=request)


@router.delete("/{user_id}/follow")
async def unfollow_user(
    user_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await unfollow_seller(db, user.id, user_id), request=request)

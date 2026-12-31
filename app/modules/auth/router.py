from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.rate_limit import rate_limiter
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.auth.schemas import (
    FirebaseLoginRequest,
    LoginRequest,
    OtpSendRequest,
    OtpVerifyRequest,
    PasswordForgotRequest,
    PasswordResetRequest,
    PhoneVerifyRequest,
    RefreshRequest,
    RegisterRequest,
    TwoFactorCodeRequest,
)
from app.modules.auth.service import (
    disable_two_factor,
    enable_two_factor,
    list_sessions,
    login_user,
    login_with_firebase_token,
    logout_all_sessions,
    logout_session,
    register_user,
    reset_password_with_otp,
    rotate_refresh_token,
    send_otp,
    setup_two_factor,
    verify_and_link_phone,
    verify_otp_and_login,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/register", status_code=201)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(f"register:{_client_ip(request)}", limit=20, window_seconds=600)
    data = await register_user(
        db,
        full_name=payload.full_name,
        email=str(payload.email) if payload.email else None,
        phone=payload.phone,
        password=payload.password,
        preferred_lang=payload.preferred_lang,
        otp_code=payload.otp_code,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return envelope(data, request=request)


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(f"login:{_client_ip(request)}", limit=30, window_seconds=600)
    data = await login_user(
        db,
        identifier=payload.identifier,
        password=payload.password,
        totp_code=payload.totp_code,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        device_name=payload.device_name,
        platform=payload.platform,
    )
    return envelope(data, request=request)


@router.post("/otp/send")
async def otp_send(
    payload: OtpSendRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(f"otp_send:{payload.phone}", limit=5, window_seconds=300)
    data = await send_otp(db, target=payload.phone, purpose=payload.purpose)
    return envelope(data, request=request)


@router.post("/otp/verify")
async def otp_verify(
    payload: OtpVerifyRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(f"otp_verify:{_client_ip(request)}", limit=20, window_seconds=300)
    data = await verify_otp_and_login(
        db,
        phone=payload.phone,
        code=payload.code,
        purpose=payload.purpose,
        full_name=payload.full_name,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return envelope(data, request=request)


@router.post("/phone/verify")
async def verify_authenticated_phone(
    payload: PhoneVerifyRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(f"phone_verify:{user.id}", limit=15, window_seconds=300)
    updated_user = await verify_and_link_phone(
        db, user=user, phone=payload.phone, code=payload.code
    )
    return envelope({"user": updated_user}, request=request)


@router.post("/firebase")
async def firebase_login(
    payload: FirebaseLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(f"firebase_login:{_client_ip(request)}", limit=30, window_seconds=600)
    data = await login_with_firebase_token(
        db,
        id_token=payload.id_token,
        preferred_lang=payload.preferred_lang,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        device_name=payload.device_name,
        platform=payload.platform,
    )
    return envelope(data, request=request)


@router.post("/refresh")
async def refresh(
    payload: RefreshRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await rotate_refresh_token(
        db,
        raw_refresh_token=payload.refresh_token,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return envelope(data, request=request)


@router.post("/password/forgot")
async def password_forgot(
    payload: PasswordForgotRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    rate_limiter.check(f"pwd_forgot:{_client_ip(request)}", limit=10, window_seconds=600)
    data = await send_otp(db, target=payload.identifier.strip(), purpose="password_reset")
    return envelope(data, request=request)


@router.post("/password/reset")
async def password_reset(
    payload: PasswordResetRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    await reset_password_with_otp(
        db,
        identifier=payload.identifier,
        code=payload.code,
        new_password=payload.new_password,
    )
    return envelope({"reset": True}, request=request)


@router.get("/sessions")
async def get_sessions(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_sessions(db, user.id), request=request)


@router.delete("/sessions/{session_id}")
async def delete_session(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await logout_session(db, user.id, session_id)
    return envelope({"revoked": True}, request=request)


@router.post("/logout-all")
async def logout_all(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await logout_all_sessions(db, user.id)
    return envelope({"revoked_all": True}, request=request)


@router.post("/2fa/setup")
async def two_factor_setup(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await setup_two_factor(db, user), request=request)


@router.post("/2fa/enable")
async def two_factor_enable(
    payload: TwoFactorCodeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await enable_two_factor(db, user, payload.code), request=request)


@router.post("/2fa/disable")
async def two_factor_disable(
    payload: TwoFactorCodeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await disable_two_factor(db, user, payload.code), request=request)

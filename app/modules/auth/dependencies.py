from collections.abc import Callable

import jwt
from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.modules.auth.models import User, UserSession
from app.modules.auth.service import user_permission_codes


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


async def get_current_user(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    token = _extract_bearer(authorization)
    if not token:
        raise UnauthorizedError("AUTH_MISSING_TOKEN", "Authorization bearer token required.")
    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("AUTH_TOKEN_EXPIRED", "Access token expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("AUTH_TOKEN_INVALID", "Invalid access token.") from exc

    user_id = payload["sub"]
    session_id = payload.get("sid")
    if session_id:
        session = await db.scalar(select(UserSession).where(UserSession.id == session_id))
        if session is None or session.revoked_at is not None:
            raise UnauthorizedError("AUTH_SESSION_REVOKED", "Session has been revoked.")

    user = await db.scalar(select(User).where(User.id == user_id, User.deleted_at.is_(None)))
    if user is None:
        raise UnauthorizedError("AUTH_USER_NOT_FOUND", "User not found.")
    if user.status != "active":
        raise ForbiddenError("ACCOUNT_INACTIVE", f"Account is {user.status}.")
    return user


async def get_optional_user(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    token = _extract_bearer(authorization)
    if not token:
        return None
    try:
        return await get_current_user(authorization=authorization, db=db)
    except (UnauthorizedError, ForbiddenError):
        return None


def require_permission(permission_code: str) -> Callable:
    async def _dependency(user: User = Depends(get_current_user)) -> User:
        if permission_code not in user_permission_codes(user):
            raise ForbiddenError(
                "PERMISSION_DENIED", f"Missing required permission: {permission_code}"
            )
        return user

    return _dependency

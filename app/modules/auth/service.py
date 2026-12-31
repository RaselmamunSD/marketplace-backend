from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import utcnow
from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
)
from app.core.security import (
    create_access_token,
    generate_opaque_token,
    generate_otp_code,
    generate_totp_secret,
    hash_password,
    hash_token,
    verify_password,
    verify_totp_code,
)
from app.modules.auth.models import (
    OtpChallenge,
    Permission,
    Role,
    RolePermission,
    User,
    UserDevice,
    UserProfile,
    UserRole,
    UserSession,
)
from app.modules.auth.schemas import normalize_bd_phone

DEFAULT_PERMISSIONS = [
    ("listings:create", "listings", "create"),
    ("listings:manage_own", "listings", "manage_own"),
    ("moderation:approve", "moderation", "approve"),
    ("moderation:reject", "moderation", "reject"),
    ("categories:manage", "categories", "manage"),
    ("locations:manage", "locations", "manage"),
    ("users:manage", "users", "manage"),
    ("finance:manage", "finance", "manage"),
    ("audit:read", "audit", "read"),
]

DEFAULT_ROLES: dict[str, tuple[str, list[str]]] = {
    "registered_buyer": ("Registered Buyer", []),
    "individual_seller": ("Individual Seller", ["listings:create", "listings:manage_own"]),
    "business_seller": ("Business Seller", ["listings:create", "listings:manage_own"]),
    "shop_owner": ("Shop Owner", ["listings:create", "listings:manage_own"]),
    "dealer": ("Dealer", ["listings:create", "listings:manage_own"]),
    "recruiter": ("Recruiter", ["listings:create", "listings:manage_own"]),
    "service_provider": ("Service Provider", ["listings:create", "listings:manage_own"]),
    "content_moderator": ("Content Moderator", ["moderation:approve", "moderation:reject"]),
    "customer_support": ("Customer Support Agent", []),
    "finance_manager": ("Finance Manager", ["finance:manage"]),
    "admin": (
        "Admin",
        [
            "listings:create",
            "listings:manage_own",
            "moderation:approve",
            "moderation:reject",
            "categories:manage",
            "locations:manage",
            "users:manage",
            "audit:read",
        ],
    ),
    "super_admin": ("Super Admin", [p[0] for p in DEFAULT_PERMISSIONS]),
}


async def ensure_default_roles(db: AsyncSession) -> None:
    perm_map: dict[str, Permission] = {}
    existing_perms = {p.code: p for p in (await db.scalars(select(Permission))).all()}
    for code, resource, action in DEFAULT_PERMISSIONS:
        perm = existing_perms.get(code)
        if perm is None:
            perm = Permission(code=code, resource=resource, action=action)
            db.add(perm)
            await db.flush()
        perm_map[code] = perm

    existing_roles = {r.code: r for r in (await db.scalars(select(Role))).all()}
    existing_links = {
        (rp.role_id, rp.permission_id) for rp in (await db.scalars(select(RolePermission))).all()
    }
    for code, (name, perm_codes) in DEFAULT_ROLES.items():
        role = existing_roles.get(code)
        if role is None:
            role = Role(code=code, name=name)
            db.add(role)
            await db.flush()
        for pc in perm_codes:
            p = perm_map[pc]
            if (role.id, p.id) not in existing_links:
                db.add(RolePermission(role_id=role.id, permission_id=p.id))
                existing_links.add((role.id, p.id))
    await db.commit()


def user_permission_codes(user: User) -> set[str]:
    codes: set[str] = set()
    for role in user.roles:
        for perm in role.permissions:
            codes.add(perm.code)
    return codes


def user_role_codes(user: User) -> list[str]:
    return sorted({r.code for r in user.roles})


def serialize_user(user: User) -> dict:
    profile = user.profile
    return {
        "id": user.id,
        "email": user.email,
        "phone": user.phone,
        "email_verified": user.email_verified,
        "phone_verified": user.phone_verified,
        "is_verified_seller": user.is_verified_seller,
        "is_verified_business": user.is_verified_business,
        "two_factor_enabled": user.two_factor_enabled,
        "status": user.status,
        "roles": user_role_codes(user),
        "full_name": profile.full_name if profile else "",
        "avatar_url": profile.avatar_url if profile else None,
        "preferred_lang": profile.preferred_lang if profile else "bn",
    }


async def _find_user_by_identifier(db: AsyncSession, identifier: str) -> User | None:
    ident = identifier.strip()
    if "@" in ident:
        return await db.scalar(
            select(User).where(User.email == ident.lower(), User.deleted_at.is_(None))
        )
    try:
        phone = normalize_bd_phone(ident)
    except ValueError:
        return None
    return await db.scalar(select(User).where(User.phone == phone, User.deleted_at.is_(None)))


async def _assign_role(db: AsyncSession, user: User, role_code: str) -> None:
    role = await db.scalar(select(Role).where(Role.code == role_code))
    if role is None:
        await ensure_default_roles(db)
        role = await db.scalar(select(Role).where(Role.code == role_code))
    assert role is not None
    existing = await db.scalar(
        select(UserRole).where(UserRole.user_id == user.id, UserRole.role_id == role.id)
    )
    if existing is None:
        db.add(UserRole(user_id=user.id, role_id=role.id))


async def _issue_session_tokens(
    db: AsyncSession,
    user: User,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
    device_name: str | None = None,
    platform: str = "web",
    token_family_id: str | None = None,
) -> dict:
    settings = get_settings()
    device = UserDevice(
        user_id=user.id,
        device_name=device_name,
        platform=platform,
        user_agent=user_agent,
    )
    db.add(device)
    await db.flush()

    raw_refresh = generate_opaque_token()
    session = UserSession(
        user_id=user.id,
        device_id=device.id,
        refresh_token_hash=hash_token(raw_refresh),
        token_family_id=token_family_id or generate_opaque_token(16)[:36],
        ip_address=ip_address,
        user_agent=user_agent,
        expires_at=utcnow() + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(session)
    user.last_login_at = utcnow()
    await db.flush()
    reloaded_user = await db.scalar(
        select(User).where(User.id == user.id).execution_options(populate_existing=True)
    )
    assert reloaded_user is not None

    access_token, expires_in = create_access_token(
        reloaded_user.id,
        roles=user_role_codes(reloaded_user),
        session_id=session.id,
    )
    user_payload = serialize_user(reloaded_user)
    await db.commit()
    return {
        "access_token": access_token,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "expires_in": expires_in,
        "session_id": session.id,
        "user": user_payload,
    }


async def register_user(
    db: AsyncSession,
    *,
    full_name: str,
    email: str | None,
    phone: str | None,
    password: str,
    preferred_lang: str = "bn",
    otp_code: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict:
    norm_email = email.lower().strip() if email else None
    if norm_email and await db.scalar(select(User).where(User.email == norm_email)):
        raise ConflictError("EMAIL_EXISTS", "An account with this email already exists.")
    if phone and await db.scalar(select(User).where(User.phone == phone)):
        raise ConflictError("PHONE_EXISTS", "An account with this phone number already exists.")

    phone_verified = False
    if otp_code is not None:
        if not phone:
            raise AppError("PHONE_REQUIRED", "Phone number is required to verify OTP.", status_code=422)
        await _consume_otp(db, target=phone, purpose="verify_phone", code=otp_code)
        phone_verified = True

    user = User(
        email=norm_email,
        phone=phone,
        phone_verified=phone_verified,
        password_hash=hash_password(password),
        status="active",
    )
    db.add(user)
    await db.flush()

    db.add(UserProfile(user_id=user.id, full_name=full_name.strip(), preferred_lang=preferred_lang))
    await _assign_role(db, user, "registered_buyer")
    await _assign_role(db, user, "individual_seller")
    await db.flush()

    return await _issue_session_tokens(
        db, user, ip_address=ip_address, user_agent=user_agent, platform="web"
    )


async def login_user(
    db: AsyncSession,
    *,
    identifier: str,
    password: str,
    totp_code: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    device_name: str | None = None,
    platform: str = "web",
) -> dict:
    settings = get_settings()
    user = await _find_user_by_identifier(db, identifier)
    if user is None or not user.password_hash:
        raise UnauthorizedError("AUTH_INVALID_CREDENTIALS", "Invalid credentials.")

    if user.status != "active":
        raise ForbiddenError("ACCOUNT_INACTIVE", f"Account is {user.status}.")

    now = utcnow()
    if user.locked_until and user.locked_until.replace(tzinfo=timezone.utc) > now:
        raise ForbiddenError("ACCOUNT_LOCKED", "Account temporarily locked due to failed logins.")

    if not verify_password(password, user.password_hash):
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= settings.login_max_attempts:
            lock_minutes = min(60, 2 ** (user.failed_login_attempts - settings.login_max_attempts))
            user.locked_until = now + timedelta(minutes=lock_minutes)
        await db.commit()
        raise UnauthorizedError("AUTH_INVALID_CREDENTIALS", "Invalid credentials.")

    if user.two_factor_enabled:
        if not totp_code:
            raise ForbiddenError("AUTH_2FA_REQUIRED", "Two-factor authentication code required.")
        if not user.two_factor_secret or not verify_totp_code(user.two_factor_secret, totp_code):
            raise UnauthorizedError("AUTH_INVALID_2FA", "Invalid two-factor authentication code.")

    user.failed_login_attempts = 0
    user.locked_until = None
    return await _issue_session_tokens(
        db,
        user,
        ip_address=ip_address,
        user_agent=user_agent,
        device_name=device_name,
        platform=platform,
    )


async def send_otp(db: AsyncSession, *, target: str, purpose: str) -> dict:
    settings = get_settings()
    code = generate_otp_code(6)
    challenge = OtpChallenge(
        target=target,
        purpose=purpose,
        code_hash=hash_token(code),
        expires_at=utcnow() + timedelta(seconds=settings.otp_expire_seconds),
    )
    db.add(challenge)
    await db.commit()
    payload: dict = {"sent": True, "expires_in": settings.otp_expire_seconds}
    # Sandbox only — never expose raw OTP codes in staging/production
    if settings.sms_provider == "sandbox" and not settings.is_production:
        payload["sandbox_otp"] = code
    return payload


async def _consume_otp(db: AsyncSession, *, target: str, purpose: str, code: str) -> None:
    settings = get_settings()
    challenge = await db.scalar(
        select(OtpChallenge)
        .where(
            OtpChallenge.target == target,
            OtpChallenge.purpose == purpose,
            OtpChallenge.consumed_at.is_(None),
        )
        .order_by(OtpChallenge.created_at.desc())
        .limit(1)
    )
    if challenge is None:
        raise UnauthorizedError("OTP_INVALID", "No active OTP challenge found.")
    if challenge.expires_at.replace(tzinfo=timezone.utc) < utcnow():
        raise UnauthorizedError("OTP_EXPIRED", "OTP code has expired.")
    if challenge.attempts >= settings.otp_max_attempts:
        raise ForbiddenError("OTP_LOCKED", "Too many invalid OTP attempts.")
    if challenge.code_hash != hash_token(code):
        challenge.attempts += 1
        await db.commit()
        raise UnauthorizedError("OTP_INVALID", "Invalid OTP code.")
    challenge.consumed_at = utcnow()
    await db.flush()


async def verify_otp_and_login(
    db: AsyncSession,
    *,
    phone: str,
    code: str,
    purpose: str,
    full_name: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict:
    await _consume_otp(db, target=phone, purpose=purpose, code=code)
    user = await db.scalar(select(User).where(User.phone == phone, User.deleted_at.is_(None)))
    if user is None:
        if purpose != "login":
            raise NotFoundError("USER_NOT_FOUND", "User not found.")
        user = User(phone=phone, phone_verified=True, status="active")
        db.add(user)
        await db.flush()
        db.add(UserProfile(user_id=user.id, full_name=full_name or "AponBazar User"))
        await _assign_role(db, user, "registered_buyer")
        await _assign_role(db, user, "individual_seller")
    else:
        if user.status != "active":
            raise ForbiddenError("ACCOUNT_INACTIVE", f"Account is {user.status}.")
        user.phone_verified = True
    await db.flush()
    return await _issue_session_tokens(db, user, ip_address=ip_address, user_agent=user_agent)


async def verify_and_link_phone(
    db: AsyncSession, *, user: User, phone: str, code: str
) -> dict:
    """Verify phone OTP for an already-authenticated user (e.g. after first Google sign-in)."""
    existing = await db.scalar(
        select(User).where(User.phone == phone, User.id != user.id, User.deleted_at.is_(None))
    )
    if existing is not None:
        raise ConflictError("PHONE_EXISTS", "This phone number is already linked to another account.")
    await _consume_otp(db, target=phone, purpose="verify_phone", code=code)
    user.phone = phone
    user.phone_verified = True
    await db.commit()
    reloaded = await db.scalar(
        select(User).where(User.id == user.id).execution_options(populate_existing=True)
    )
    assert reloaded is not None
    return serialize_user(reloaded)


async def reset_password_with_otp(
    db: AsyncSession, *, identifier: str, code: str, new_password: str
) -> None:
    user = await _find_user_by_identifier(db, identifier)
    if user is None:
        raise NotFoundError("USER_NOT_FOUND", "Account not found.")
    target = user.phone if user.phone and "@" not in identifier else (user.email or identifier)
    await _consume_otp(db, target=target, purpose="password_reset", code=code)
    user.password_hash = hash_password(new_password)
    user.failed_login_attempts = 0
    user.locked_until = None
    await logout_all_sessions(db, user.id, commit=False)
    await db.commit()


async def login_with_firebase_token(
    db: AsyncSession,
    *,
    id_token: str,
    preferred_lang: str = "bn",
    ip_address: str | None = None,
    user_agent: str | None = None,
    device_name: str | None = None,
    platform: str = "web",
) -> dict:
    from app.modules.auth.firebase import verify_firebase_id_token

    claims = await verify_firebase_id_token(id_token)
    email = str(claims["email"]).lower().strip()
    display_name = (claims.get("name") or email.split("@")[0])[:120]
    picture = claims.get("picture")

    user = await db.scalar(select(User).where(User.email == email, User.deleted_at.is_(None)))
    if user is None:
        user = User(email=email, email_verified=True, status="active")
        db.add(user)
        await db.flush()
        db.add(
            UserProfile(
                user_id=user.id,
                full_name=display_name,
                avatar_url=str(picture)[:500] if picture else None,
                preferred_lang=preferred_lang,
            )
        )
        await _assign_role(db, user, "registered_buyer")
        await _assign_role(db, user, "individual_seller")
    else:
        if user.status != "active":
            raise ForbiddenError("ACCOUNT_INACTIVE", f"Account is {user.status}.")
        user.email_verified = True
        if user.profile and not user.profile.avatar_url and picture:
            user.profile.avatar_url = str(picture)[:500]

    await db.flush()
    return await _issue_session_tokens(
        db,
        user,
        ip_address=ip_address,
        user_agent=user_agent,
        device_name=device_name,
        platform=platform,
    )


async def rotate_refresh_token(
    db: AsyncSession,
    *,
    raw_refresh_token: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict:
    token_hash = hash_token(raw_refresh_token)
    session = await db.scalar(
        select(UserSession).where(UserSession.refresh_token_hash == token_hash)
    )
    if session is None:
        raise UnauthorizedError("AUTH_REFRESH_INVALID", "Invalid refresh token.")

    # Reuse detection: an already-rotated or revoked token signals possible theft!
    if session.rotated_at is not None or session.revoked_at is not None:
        await db.execute(
            update(UserSession)
            .where(
                UserSession.token_family_id == session.token_family_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=utcnow())
        )
        await db.commit()
        raise UnauthorizedError(
            "AUTH_REFRESH_REUSED",
            "Refresh token reuse detected. All sessions in this family were revoked.",
        )

    if session.expires_at.replace(tzinfo=timezone.utc) < utcnow():
        raise UnauthorizedError("AUTH_REFRESH_EXPIRED", "Refresh token expired.")

    user = await db.scalar(
        select(User).where(User.id == session.user_id, User.deleted_at.is_(None))
    )
    if user is None or user.status != "active":
        raise UnauthorizedError("ACCOUNT_INACTIVE", "Account unavailable.")

    session.rotated_at = utcnow()
    session.revoked_at = utcnow()
    await db.flush()

    return await _issue_session_tokens(
        db,
        user,
        ip_address=ip_address,
        user_agent=user_agent,
        token_family_id=session.token_family_id,
    )


async def logout_session(db: AsyncSession, user_id: str, session_id: str) -> None:
    session = await db.scalar(
        select(UserSession).where(UserSession.id == session_id, UserSession.user_id == user_id)
    )
    if session is None:
        raise NotFoundError("SESSION_NOT_FOUND", "Session not found.")
    session.revoked_at = utcnow()
    await db.commit()


async def logout_all_sessions(db: AsyncSession, user_id: str, *, commit: bool = True) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    if commit:
        await db.commit()


async def list_sessions(db: AsyncSession, user_id: str) -> list[dict]:
    rows = (
        await db.scalars(
            select(UserSession)
            .where(UserSession.user_id == user_id)
            .order_by(UserSession.created_at.desc())
        )
    ).all()
    return [
        {
            "id": s.id,
            "ip_address": s.ip_address,
            "user_agent": s.user_agent,
            "created_at": s.created_at.isoformat(),
            "expires_at": s.expires_at.isoformat(),
            "revoked_at": s.revoked_at.isoformat() if s.revoked_at else None,
        }
        for s in rows
    ]


async def setup_two_factor(db: AsyncSession, user: User) -> dict:
    secret = generate_totp_secret()
    user.two_factor_secret = secret
    user.two_factor_enabled = False
    await db.commit()
    label = user.email or user.phone or user.id
    return {
        "secret": secret,
        "otpauth_uri": f"otpauth://totp/AponBazar:{label}?secret={secret}&issuer=AponBazar",
    }


async def enable_two_factor(db: AsyncSession, user: User, code: str) -> dict:
    if not user.two_factor_secret:
        raise AppError("TWO_FACTOR_NOT_INITIALIZED", "Call 2FA setup first.", status_code=400)
    if not verify_totp_code(user.two_factor_secret, code):
        raise UnauthorizedError("AUTH_INVALID_2FA", "Invalid TOTP verification code.")
    user.two_factor_enabled = True
    await db.commit()
    return {"two_factor_enabled": True}


async def disable_two_factor(db: AsyncSession, user: User, code: str) -> dict:
    if not user.two_factor_enabled or not user.two_factor_secret:
        return {"two_factor_enabled": False}
    if not verify_totp_code(user.two_factor_secret, code):
        raise UnauthorizedError("AUTH_INVALID_2FA", "Invalid TOTP verification code.")
    user.two_factor_enabled = False
    user.two_factor_secret = None
    await db.commit()
    return {"two_factor_enabled": False}


def assert_permission(user: User, permission_code: str) -> None:
    if permission_code not in user_permission_codes(user):
        raise ForbiddenError("PERMISSION_DENIED", f"Missing required permission: {permission_code}")

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import utcnow
from app.core.exceptions import ConflictError, NotFoundError
from app.modules.auth.models import SellerFollower, User, UserConsent
from app.modules.auth.service import logout_all_sessions, serialize_user


async def get_me(user: User) -> dict:
    data = serialize_user(user)
    if user.profile:
        data["bio"] = user.profile.bio
        data["default_area_id"] = user.profile.default_area_id
        data["notification_prefs"] = user.profile.notification_prefs
        data["privacy_settings"] = user.profile.privacy_settings
    return data


async def update_me(db: AsyncSession, user: User, updates: dict) -> dict:
    profile = user.profile
    assert profile is not None
    for field in ("full_name", "bio", "avatar_url", "preferred_lang", "default_area_id"):
        if field in updates and updates[field] is not None:
            setattr(profile, field, updates[field])
    await db.commit()
    await db.refresh(user)
    return await get_me(user)


async def update_preferences(
    db: AsyncSession,
    user: User,
    *,
    notification_prefs: dict | None,
    privacy_settings: dict | None,
) -> dict:
    profile = user.profile
    assert profile is not None
    if notification_prefs is not None:
        merged = dict(profile.notification_prefs or {})
        merged.update(notification_prefs)
        profile.notification_prefs = merged
    if privacy_settings is not None:
        merged = dict(profile.privacy_settings or {})
        merged.update(privacy_settings)
        profile.privacy_settings = merged
    await db.commit()
    return {
        "notification_prefs": profile.notification_prefs,
        "privacy_settings": profile.privacy_settings,
    }


async def get_consents(db: AsyncSession, user_id: str) -> list[dict]:
    rows = (
        await db.scalars(select(UserConsent).where(UserConsent.user_id == user_id))
    ).all()
    return [
        {
            "consent_type": r.consent_type,
            "granted": r.granted,
            "policy_version": r.policy_version,
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


async def upsert_consents(db: AsyncSession, user_id: str, items: list[dict]) -> list[dict]:
    existing = {
        r.consent_type: r
        for r in (
            await db.scalars(select(UserConsent).where(UserConsent.user_id == user_id))
        ).all()
    }
    for item in items:
        row = existing.get(item["consent_type"])
        if row is None:
            db.add(
                UserConsent(
                    user_id=user_id,
                    consent_type=item["consent_type"],
                    granted=item["granted"],
                    policy_version=item["policy_version"],
                )
            )
        else:
            row.granted = item["granted"]
            row.policy_version = item["policy_version"]
    await db.commit()
    return await get_consents(db, user_id)


async def get_public_profile(db: AsyncSession, user_id: str) -> dict:
    user = await db.scalar(select(User).where(User.id == user_id, User.deleted_at.is_(None)))
    if user is None or user.status != "active":
        raise NotFoundError("USER_NOT_FOUND", "Seller not found.")
    followers_count = await db.scalar(
        select(func.count()).select_from(SellerFollower).where(SellerFollower.seller_id == user.id)
    )
    profile = user.profile
    return {
        "id": user.id,
        "full_name": profile.full_name if profile else "",
        "avatar_url": profile.avatar_url if profile else None,
        "bio": profile.bio if profile else None,
        "phone_verified": user.phone_verified,
        "is_verified_seller": user.is_verified_seller,
        "is_verified_business": user.is_verified_business,
        "member_since": user.created_at.isoformat(),
        "followers_count": followers_count or 0,
        "response_rate": float(profile.response_rate) if profile and profile.response_rate else None,
        "avg_response_seconds": profile.avg_response_seconds if profile else None,
    }


async def follow_seller(db: AsyncSession, follower_id: str, seller_id: str) -> dict:
    if follower_id == seller_id:
        raise ConflictError("CANNOT_FOLLOW_SELF", "You cannot follow yourself.")
    seller = await db.scalar(select(User).where(User.id == seller_id, User.deleted_at.is_(None)))
    if seller is None or seller.status != "active":
        raise NotFoundError("USER_NOT_FOUND", "Seller not found.")
    existing = await db.scalar(
        select(SellerFollower).where(
            SellerFollower.follower_id == follower_id,
            SellerFollower.seller_id == seller_id,
        )
    )
    if existing is None:
        db.add(SellerFollower(follower_id=follower_id, seller_id=seller_id))
        await db.commit()
    return {"following": True}


async def unfollow_seller(db: AsyncSession, follower_id: str, seller_id: str) -> dict:
    existing = await db.scalar(
        select(SellerFollower).where(
            SellerFollower.follower_id == follower_id,
            SellerFollower.seller_id == seller_id,
        )
    )
    if existing is not None:
        await db.delete(existing)
        await db.commit()
    return {"following": False}


async def delete_account(db: AsyncSession, user: User) -> dict:
    """Anonymize PII, revoke sessions, and soft-delete the account."""
    user.email = None
    user.phone = None
    user.password_hash = None
    user.two_factor_enabled = False
    user.two_factor_secret = None
    user.status = "deleted"
    user.deleted_at = utcnow()
    if user.profile:
        user.profile.full_name = "Deleted User"
        user.profile.avatar_url = None
        user.profile.bio = None
    await logout_all_sessions(db, user.id, commit=False)
    await db.commit()
    return {"deleted": True}

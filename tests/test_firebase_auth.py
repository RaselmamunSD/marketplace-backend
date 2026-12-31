from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.firebase import set_firebase_verifier_override
from app.modules.auth.models import User


async def test_firebase_login_requires_config_and_links_verified_google_user(
    client: AsyncClient, db: AsyncSession
) -> None:
    set_firebase_verifier_override(None)
    unconf = await client.post(
        "/api/v1/auth/firebase",
        json={"id_token": "x" * 40, "preferred_lang": "bn"},
    )
    assert unconf.status_code == 403
    assert unconf.json()["error"]["code"] == "FIREBASE_NOT_CONFIGURED"

    def _fake_verify(_token: str) -> dict:
        return {
            "sub": "google-uid-12345",
            "email": "rasel.google@example.com",
            "email_verified": True,
            "name": "Rasel Mamun",
            "picture": "https://lh3.googleusercontent.com/avatar.png",
        }

    set_firebase_verifier_override(_fake_verify)
    try:
        r1 = await client.post(
            "/api/v1/auth/firebase",
            json={"id_token": "valid-mock-firebase-token-12345", "preferred_lang": "en"},
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()["data"]
        assert d1["user"]["email"] == "rasel.google@example.com"
        assert d1["user"]["email_verified"] is True
        assert d1["user"]["full_name"] == "Rasel Mamun"
        assert "individual_seller" in d1["user"]["roles"]
        assert d1["access_token"] and d1["refresh_token"]

        # Second sign-in reuses the existing account (no duplicate user created)
        r2 = await client.post(
            "/api/v1/auth/firebase",
            json={"id_token": "valid-mock-firebase-token-67890", "preferred_lang": "bn"},
        )
        assert r2.status_code == 200
        assert r2.json()["data"]["user"]["id"] == d1["user"]["id"]

        # Verify phone link endpoint for first-time Google user
        otp_sent = await client.post(
            "/api/v1/auth/otp/send",
            json={"phone": "01911223344", "purpose": "verify_phone"},
        )
        assert otp_sent.status_code == 200
        code = otp_sent.json()["data"]["sandbox_otp"]
        verified = await client.post(
            "/api/v1/auth/phone/verify",
            headers={"Authorization": f"Bearer {d1['access_token']}"},
            json={"phone": "01911223344", "code": code},
        )
        assert verified.status_code == 200, verified.text
        assert verified.json()["data"]["user"]["phone"] == "+8801911223344"
        assert verified.json()["data"]["user"]["phone_verified"] is True

        # Suspended account must be blocked
        user = await db.scalar(select(User).where(User.email == "rasel.google@example.com"))
        assert user is not None
        user.status = "suspended"
        await db.commit()

        r3 = await client.post(
            "/api/v1/auth/firebase",
            json={"id_token": "valid-mock-firebase-token-99999"},
        )
        assert r3.status_code == 403
    finally:
        set_firebase_verifier_override(None)


async def test_register_with_email_phone_and_otp(client: AsyncClient) -> None:
    sent = await client.post(
        "/api/v1/auth/otp/send",
        json={"phone": "01822334455", "purpose": "verify_phone"},
    )
    assert sent.status_code == 200
    code = sent.json()["data"]["sandbox_otp"]

    bad = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Nadia Islam",
            "email": "nadia@gmail.com",
            "phone": "01822334455",
            "password": "StrongPass123!",
            "otp_code": "000000",
        },
    )
    assert bad.status_code == 401

    ok = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Nadia Islam",
            "email": "nadia@gmail.com",
            "phone": "01822334455",
            "password": "StrongPass123!",
            "otp_code": code,
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["data"]["user"]["email"] == "nadia@gmail.com"
    assert ok.json()["data"]["user"]["phone"] == "+8801822334455"
    assert ok.json()["data"]["user"]["phone_verified"] is True

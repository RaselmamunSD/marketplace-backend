from httpx import AsyncClient

from app.core.security import generate_totp_code
from tests.conftest import register_and_get_headers


async def test_register_login_and_duplicate_conflict(client: AsyncClient) -> None:
    headers, reg = await register_and_get_headers(client)
    assert reg["user"]["phone"] == "+8801700000001"
    assert "registered_buyer" in reg["user"]["roles"]
    assert "individual_seller" in reg["user"]["roles"]
    assert headers["Authorization"].startswith("Bearer ")

    dup = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Dup User",
            "email": "rahim@example.com",
            "password": "StrongPass123!",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "EMAIL_EXISTS"

    login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "01700000001", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    assert login.json()["success"] is True


async def test_refresh_token_rotation_and_reuse_revokes_family(client: AsyncClient) -> None:
    _, reg = await register_and_get_headers(client)
    rt1 = reg["refresh_token"]

    rot = await client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert rot.status_code == 200
    rt2 = rot.json()["data"]["refresh_token"]
    at2 = rot.json()["data"]["access_token"]
    assert rt2 != rt1

    # Reusing already-rotated rt1 must fail AND revoke the entire session family (including rt2)
    reused = await client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "AUTH_REFRESH_REUSED"

    after_revoke = await client.post("/api/v1/auth/refresh", json={"refresh_token": rt2})
    assert after_revoke.status_code == 401

    me_after = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {at2}"})
    assert me_after.status_code == 401


async def test_otp_login_flow(client: AsyncClient) -> None:
    sent = await client.post(
        "/api/v1/auth/otp/send", json={"phone": "01811223344", "purpose": "login"}
    )
    assert sent.status_code == 200
    code = sent.json()["data"]["sandbox_otp"]

    wrong = await client.post(
        "/api/v1/auth/otp/verify", json={"phone": "01811223344", "code": "000000"}
    )
    assert wrong.status_code == 401

    ok = await client.post(
        "/api/v1/auth/otp/verify",
        json={"phone": "01811223344", "code": code, "full_name": "Karim Mia"},
    )
    assert ok.status_code == 200
    assert ok.json()["data"]["user"]["phone_verified"] is True


async def test_totp_two_factor_login(client: AsyncClient) -> None:
    headers, _ = await register_and_get_headers(client)
    setup = await client.post("/api/v1/auth/2fa/setup", headers=headers)
    assert setup.status_code == 200
    secret = setup.json()["data"]["secret"]

    code = generate_totp_code(secret)
    enabled = await client.post("/api/v1/auth/2fa/enable", headers=headers, json={"code": code})
    assert enabled.status_code == 200
    assert enabled.json()["data"]["two_factor_enabled"] is True

    blocked = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "rahim@example.com", "password": "StrongPass123!"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "AUTH_2FA_REQUIRED"

    allowed = await client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "rahim@example.com",
            "password": "StrongPass123!",
            "totp_code": generate_totp_code(secret),
        },
    )
    assert allowed.status_code == 200


async def test_login_lockout_and_logout_all(client: AsyncClient) -> None:
    headers, _ = await register_and_get_headers(client)
    for _ in range(5):
        bad = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "rahim@example.com", "password": "WrongPassword"},
        )
        assert bad.status_code == 401

    locked = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "rahim@example.com", "password": "StrongPass123!"},
    )
    assert locked.status_code == 403
    assert locked.json()["error"]["code"] == "ACCOUNT_LOCKED"

    out = await client.post("/api/v1/auth/logout-all", headers=headers)
    assert out.status_code == 200
    me = await client.get("/api/v1/users/me", headers=headers)
    assert me.status_code == 401

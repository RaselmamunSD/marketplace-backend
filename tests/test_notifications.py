import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import UserDevice
from app.modules.notifications.fcm import (
    FcmSendResult,
    build_fcm_v1_payload,
    set_fcm_sender_override,
)
from tests.conftest import grant_role, register_and_get_headers


@pytest.fixture(autouse=True)
def _reset_fcm_override():
    yield
    set_fcm_sender_override(None)


def test_build_fcm_v1_payload_coerces_data_to_strings():
    payload = build_fcm_v1_payload(
        token="fake-token-1234567890",
        title="Test",
        body="Hello world",
        data={"amount": 5000, "flag": True, "none_val": None},
        link_url="/messages",
    )
    msg = payload["message"]
    assert msg["token"] == "fake-token-1234567890"
    assert msg["notification"] == {"title": "Test", "body": "Hello world"}
    assert msg["data"] == {"amount": "5000", "flag": "True", "link_url": "/messages"}
    assert msg["android"]["notification"]["color"] == "#15B876"
    assert msg["webpush"]["fcm_options"]["link"] == "/messages"


@pytest.mark.asyncio
async def test_device_registration_dedupe_and_removal(client: AsyncClient):
    headers, _ = await register_and_get_headers(
        client, email="fcm1@example.com", phone="01711000001"
    )
    token = "fcm_web_token_abcdefghijklmnopqrstuvwxyz_01"

    r1 = await client.post(
        "/api/v1/notifications/devices",
        headers=headers,
        json={"fcm_token": token, "platform": "web", "device_name": "Chrome Windows"},
    )
    assert r1.status_code == 201, r1.text
    dev_id = r1.json()["data"]["id"]

    # Registering same token updates existing record instead of duplicating
    r2 = await client.post(
        "/api/v1/notifications/devices",
        headers=headers,
        json={"fcm_token": token, "platform": "android", "device_name": "Pixel 9"},
    )
    assert r2.status_code == 201
    assert r2.json()["data"]["id"] == dev_id
    assert r2.json()["data"]["platform"] == "android"

    listed = await client.get("/api/v1/notifications/devices", headers=headers)
    assert len(listed.json()["data"]) == 1

    removed = await client.delete(f"/api/v1/notifications/devices/{dev_id}", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["data"]["deleted"] is True

    listed_after = await client.get("/api/v1/notifications/devices", headers=headers)
    assert listed_after.json()["data"] == []


@pytest.mark.asyncio
async def test_self_test_fcm_dispatch_and_unregistered_cleanup(
    client: AsyncClient, db: AsyncSession
):
    sent_calls: list[tuple[str, str, str]] = []

    async def fake_sender(token, title, body, data, link_url):
        sent_calls.append((token, title, body))
        if token.startswith("stale_"):
            return FcmSendResult(status="unregistered", error_code="UNREGISTERED")
        return FcmSendResult(status="sent", message_id="projects/demo/messages/abc")

    set_fcm_sender_override(fake_sender)

    headers, auth_data = await register_and_get_headers(
        client, email="push@example.com", phone="01711000002"
    )
    uid = auth_data["user"]["id"]

    await client.post(
        "/api/v1/notifications/devices",
        headers=headers,
        json={"fcm_token": "active_token_123456789012345", "platform": "web"},
    )
    await client.post(
        "/api/v1/notifications/devices",
        headers=headers,
        json={"fcm_token": "stale_token_1234567890123456", "platform": "android"},
    )

    resp = await client.post(
        "/api/v1/notifications/test",
        headers=headers,
        json={"title": "Hello Push", "body": "FCM works!"},
    )
    assert resp.status_code == 200, resp.text
    notif_id = resp.json()["data"]["notification"]["id"]
    assert len(sent_calls) == 2

    # Verify stale token was pruned automatically
    remaining = (
        await db.scalars(
            select(UserDevice).where(UserDevice.user_id == uid, UserDevice.fcm_token.is_not(None))
        )
    ).all()
    assert len(remaining) == 1
    assert remaining[0].fcm_token == "active_token_123456789012345"

    # Unread count & mark read
    cnt = await client.get("/api/v1/notifications/unread-count", headers=headers)
    assert cnt.json()["data"]["unread_count"] == 1

    read = await client.post(f"/api/v1/notifications/{notif_id}/read", headers=headers)
    assert read.status_code == 200
    assert read.json()["data"]["is_read"] is True

    cnt2 = await client.get("/api/v1/notifications/unread-count", headers=headers)
    assert cnt2.json()["data"]["unread_count"] == 0


@pytest.mark.asyncio
async def test_preferences_admin_rbac_and_idor_protection(client: AsyncClient, db: AsyncSession):
    u1_headers, u1_data = await register_and_get_headers(
        client, email="u1@example.com", phone="01711000003"
    )
    u2_headers, u2_data = await register_and_get_headers(
        client, email="u2@example.com", phone="01711000004"
    )
    await grant_role(db, u1_data["user"]["id"], "admin")

    # Non-admin blocked from admin send
    denied = await client.post(
        "/api/v1/notifications/admin/send",
        headers=u2_headers,
        json={"user_id": u1_data["user"]["id"], "title": "Spam", "body": "Nope"},
    )
    assert denied.status_code == 403

    # Admin sends to u2
    sent = await client.post(
        "/api/v1/notifications/admin/send",
        headers=u1_headers,
        json={
            "user_id": u2_data["user"]["id"],
            "event_type": "system",
            "title": "Welcome!",
            "body": "Admin message for you.",
        },
    )
    assert sent.status_code == 200, sent.text
    notif_id = sent.json()["data"]["id"]

    # u1 cannot read/delete u2's notification (IDOR protection)
    idor = await client.post(f"/api/v1/notifications/{notif_id}/read", headers=u1_headers)
    assert idor.status_code == 404

    # u2 disables push & in_app; admin send respects preferences
    upd = await client.patch(
        "/api/v1/notifications/preferences",
        headers=u2_headers,
        json={"push": False, "in_app": False},
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["push"] is False
    assert upd.json()["data"]["in_app"] is False
    assert upd.json()["data"]["chat_alerts"] is True

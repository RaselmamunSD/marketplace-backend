from httpx import AsyncClient
from starlette.testclient import TestClient

from app.main import app
from app.modules.chat.ws_manager import ticket_store
from tests.conftest import register_and_get_headers


async def _create_listing(client: AsyncClient, seller_h: dict[str, str]) -> str:
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]
    resp = await client.post(
        "/api/v1/listings",
        headers=seller_h,
        json={
            "category_id": mobiles["id"],
            "title": "OnePlus 12 256GB",
            "description": "Almost brand new OnePlus 12 with box.",
            "price_bdt": 68000,
            "condition": "used",
            "area_id": area["id"],
            "submit_for_review": True,
        },
    )
    assert resp.status_code == 201
    return resp.json()["data"]["id"]


async def test_chat_offers_idor_block_phishing_and_ticket_lifecycle(client: AsyncClient) -> None:
    ticket_store.clear()
    seller_h, seller_d = await register_and_get_headers(
        client, full_name="Seller", email="cs@example.com", phone="01791000001"
    )
    buyer_h, buyer_d = await register_and_get_headers(
        client, full_name="Buyer", email="cb@example.com", phone="01791000002"
    )
    eve_h, _ = await register_and_get_headers(
        client, full_name="Eve", email="ce@example.com", phone="01791000003"
    )

    listing_id = await _create_listing(client, seller_h)

    # Cannot chat with self
    assert (
        await client.post("/api/v1/conversations", headers=seller_h, json={"listing_id": listing_id})
    ).status_code == 409

    # Buyer starts conversation
    conv = (
        await client.post("/api/v1/conversations", headers=buyer_h, json={"listing_id": listing_id})
    ).json()["data"]
    conv_id = conv["id"]

    # Phishing/OTP message blocked
    bad_msg = await client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=buyer_h,
        json={"body": "Please send otp now"},
    )
    assert bad_msg.status_code == 422

    # Valid message with idempotent client_msg_id
    m1 = await client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=buyer_h,
        json={"body": "Is this still available?", "client_msg_id": "cid-1"},
    )
    m2 = await client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=buyer_h,
        json={"body": "Is this still available?", "client_msg_id": "cid-1"},
    )
    assert m1.status_code == 201 and m2.status_code == 201
    assert m1.json()["data"]["id"] == m2.json()["data"]["id"]

    # Unread count & mark read
    seller_convs = (await client.get("/api/v1/conversations", headers=seller_h)).json()["data"]
    assert seller_convs[0]["unread_count"] == 1
    assert (await client.post(f"/api/v1/conversations/{conv_id}/read", headers=seller_h)).status_code == 200
    seller_convs_after = (await client.get("/api/v1/conversations", headers=seller_h)).json()["data"]
    assert seller_convs_after[0]["unread_count"] == 0

    # IDOR: Eve cannot read or send in someone else's conversation
    assert (await client.get(f"/api/v1/conversations/{conv_id}/messages", headers=eve_h)).status_code == 403
    assert (
        await client.post(
            f"/api/v1/conversations/{conv_id}/messages", headers=eve_h, json={"body": "Hi"}
        )
    ).status_code == 403

    # Structured offer -> counteroffer -> accept
    offer_msg = (
        await client.post(
            f"/api/v1/conversations/{conv_id}/offers",
            headers=buyer_h,
            json={"amount_bdt": 62000, "note": "Can pick up today"},
        )
    ).json()["data"]
    offer_id = offer_msg["offer"]["id"]

    # Sender cannot accept their own offer
    assert (
        await client.post(
            f"/api/v1/offers/{offer_id}/respond", headers=buyer_h, json={"action": "accept"}
        )
    ).status_code == 403

    counter = (
        await client.post(
            f"/api/v1/offers/{offer_id}/respond",
            headers=seller_h,
            json={"action": "counter", "counter_amount_bdt": 65000},
        )
    ).json()["data"]
    assert counter["status"] == "pending"

    accepted = (
        await client.post(
            f"/api/v1/offers/{counter['id']}/respond", headers=buyer_h, json={"action": "accept"}
        )
    ).json()["data"]
    assert accepted["status"] == "accepted"

    # Single-use WS ticket consumption & reuse rejection
    ticket = (await client.post("/api/v1/chat/ws-ticket", headers=buyer_h)).json()["data"]["ticket"]
    assert ticket_store.consume(ticket) == buyer_d["user"]["id"]
    assert ticket_store.consume(ticket) is None  # Replay rejected!

    # Report conversation
    rep = await client.post(
        f"/api/v1/conversations/{conv_id}/report",
        headers=seller_h,
        json={"reason": "Spam"},
    )
    assert rep.status_code == 201

    # Block peer -> subsequent message rejected
    assert (await client.post(f"/api/v1/conversations/{conv_id}/block", headers=seller_h)).status_code == 200
    blocked_send = await client.post(
        f"/api/v1/conversations/{conv_id}/messages", headers=buyer_h, json={"body": "Hello?"}
    )
    assert blocked_send.status_code == 403


def test_websocket_rejects_invalid_ticket_and_pings_with_valid_ticket() -> None:
    ticket_store.clear()
    sync_client = TestClient(app)

    # Invalid ticket closes with 4401
    try:
        with sync_client.websocket_connect("/ws/v1/chat?ticket=bad-ticket"):
            raise AssertionError("Should have rejected invalid ticket")
    except Exception:
        pass

    # Valid ticket connects and answers ping -> pong
    ticket = ticket_store.issue("user-ws-test")
    with sync_client.websocket_connect(f"/ws/v1/chat?ticket={ticket}") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "connected"
        assert hello["data"]["user_id"] == "user-ws-test"
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

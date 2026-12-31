from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import grant_role, register_and_get_headers


async def _get_mobiles_and_area(client: AsyncClient) -> tuple[str, str]:
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    resolved = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]
    return mobiles["id"], resolved["area"]["id"]


async def test_listing_lifecycle_privacy_idor_and_favorites(
    client: AsyncClient, db: AsyncSession
) -> None:
    seller_h, _ = await register_and_get_headers(
        client, full_name="Seller", email="seller@example.com", phone="01733333333"
    )
    buyer_h, _ = await register_and_get_headers(
        client, full_name="Buyer", email="buyer@example.com", phone="01744444444"
    )
    cat_id, area_id = await _get_mobiles_and_area(client)

    # Create draft (hidden exact GPS)
    draft_resp = await client.post(
        "/api/v1/listings",
        headers=seller_h,
        json={
            "category_id": cat_id,
            "title": "iPhone 15 Pro 256GB",
            "description": "Barely used phone with original box and charger.",
            "price_bdt": 108000,
            "price_type": "negotiable",
            "condition": "used",
            "brand": "Apple",
            "model": "iPhone 15 Pro",
            "show_phone": False,
            "area_id": area_id,
            "exact_lat": 23.807123,
            "exact_lon": 90.369456,
            "attributes": {"storage_gb": "256"},
            "submit_for_review": False,
        },
    )
    assert draft_resp.status_code == 201
    ad_id = draft_resp.json()["data"]["id"]
    assert draft_resp.json()["data"]["status"] == "draft"

    # Buyer cannot see draft or edit seller's listing (IDOR defense)
    assert (await client.get(f"/api/v1/listings/{ad_id}", headers=buyer_h)).status_code == 404
    assert (
        await client.patch(f"/api/v1/listings/{ad_id}", headers=buyer_h, json={"title": "Hacked"})
    ).status_code == 403

    # Publish
    pub = await client.post(f"/api/v1/listings/{ad_id}/publish", headers=seller_h)
    assert pub.status_code == 200
    assert pub.json()["data"]["status"] == "active"

    # Public detail excludes exact GPS & contact phone when show_phone=False
    detail = await client.get(f"/api/v1/listings/{ad_id}", headers=buyer_h)
    assert detail.status_code == 200
    d = detail.json()["data"]
    assert "exact_lat" not in d["location"]
    assert "contact_phone" not in d
    assert d["views_count"] == 1
    assert (await client.get(f"/api/v1/listings/{ad_id}/phone")).status_code == 403

    # Favorites
    assert (await client.post(f"/api/v1/favorites/{ad_id}", headers=buyer_h)).status_code == 200
    favs = (await client.get("/api/v1/favorites", headers=buyer_h)).json()["data"]
    assert len(favs) == 1

    # Pause -> Resume -> Reserve -> Sold; invalid Sold -> Active fails
    assert (await client.post(f"/api/v1/listings/{ad_id}/pause", headers=seller_h)).status_code == 200
    assert (await client.post(f"/api/v1/listings/{ad_id}/resume", headers=seller_h)).status_code == 200
    assert (await client.post(f"/api/v1/listings/{ad_id}/reserve", headers=seller_h)).status_code == 200
    sold = await client.post(f"/api/v1/listings/{ad_id}/sold", headers=seller_h)
    assert sold.status_code == 200
    assert sold.json()["data"]["seo_robots"] == "noindex, follow"
    bad_transition = await client.post(f"/api/v1/listings/{ad_id}/resume", headers=seller_h)
    assert bad_transition.status_code == 409

    # Moderator approval RBAC check on a separate pending-capable transition
    mod_h, mod_data = await register_and_get_headers(
        client, full_name="Mod", email="mod@example.com", phone="01755555555"
    )
    await grant_role(db, mod_data["user"]["id"], "content_moderator")
    dup = await client.post(f"/api/v1/listings/{ad_id}/duplicate", headers=seller_h)
    assert dup.status_code == 201
    assert dup.json()["data"]["status"] == "draft"
    # Buyer cannot approve
    assert (
        await client.post(f"/api/v1/listings/{dup.json()['data']['id']}/approve", headers=buyer_h, json={})
    ).status_code == 403


async def test_listing_quota_and_attribute_validation(client: AsyncClient) -> None:
    seller_h, _ = await register_and_get_headers(client, email="q@example.com", phone="01766666666")
    cat_id, area_id = await _get_mobiles_and_area(client)

    bad_attr = await client.post(
        "/api/v1/listings",
        headers=seller_h,
        json={
            "category_id": cat_id,
            "title": "Bad Storage Phone",
            "description": "Invalid select option test listing.",
            "price_bdt": 15000,
            "condition": "used",
            "area_id": area_id,
            "attributes": {"storage_gb": "9999"},
            "submit_for_review": True,
        },
    )
    assert bad_attr.status_code == 422

    # Mobiles free_ad_limit is 5
    for i in range(5):
        r = await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": cat_id,
                "title": f"Phone Ad #{i}",
                "description": "Valid listing description for quota test.",
                "price_bdt": 10000 + i * 1000,
                "condition": "used",
                "area_id": area_id,
                "submit_for_review": True,
            },
        )
        assert r.status_code == 201

    over = await client.post(
        "/api/v1/listings",
        headers=seller_h,
        json={
            "category_id": cat_id,
            "title": "Phone Ad Over Quota",
            "description": "Should fail with quota exceeded error.",
            "price_bdt": 20000,
            "condition": "used",
            "area_id": area_id,
            "submit_for_review": True,
        },
    )
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "LISTING_QUOTA_EXCEEDED"

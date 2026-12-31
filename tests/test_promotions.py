from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin.models import AuditLog
from app.modules.listings.models import Listing
from tests.conftest import grant_role, register_and_get_headers


async def test_promotions_plans_coupons_activation_cancel_and_rbac(
    client: AsyncClient, db: AsyncSession
) -> None:
    seller_h, _ = await register_and_get_headers(client, email="psel@example.com", phone="01733330001")
    other_h, _ = await register_and_get_headers(client, email="poth@example.com", phone="01733330002")
    admin_h, admin_data = await register_and_get_headers(
        client, email="padm@example.com", phone="01733330003"
    )
    await grant_role(db, admin_data["user"]["id"], "admin")

    # Default plans seeded automatically
    plans = (await client.get("/api/v1/promotions/plans")).json()["data"]
    assert len(plans) == 4
    assert {p["code"] for p in plans} == {"boost_3d", "top_7d", "featured_14d", "vip_30d"}

    # Create active listing
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]
    ad = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "iPhone 15 Pro Featured",
                "description": "Brand new sealed unit in Dhaka.",
                "price_bdt": 135000,
                "condition": "new",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    # Non-admin cannot create plans/coupons
    assert (
        await client.post(
            "/api/v1/admin/promotions/coupons",
            headers=seller_h,
            json={"code": "SAVE20", "discount_type": "percent", "discount_value": 20},
        )
    ).status_code == 403

    # Admin creates 20% coupon (max_uses=1)
    coupon = await client.post(
        "/api/v1/admin/promotions/coupons",
        headers=admin_h,
        json={"code": "SAVE20", "discount_type": "percent", "discount_value": 20, "max_uses": 1},
    )
    assert coupon.status_code == 201

    # Other user cannot promote seller's listing (IDOR check)
    assert (
        await client.post(
            "/api/v1/promotions",
            headers=other_h,
            json={"listing_id": ad["id"], "plan_code": "featured_14d"},
        )
    ).status_code == 403

    # Seller creates promotion order with coupon (999 - 20% = 799.2)
    order = await client.post(
        "/api/v1/promotions",
        headers=seller_h,
        json={"listing_id": ad["id"], "plan_code": "featured_14d", "coupon_code": "SAVE20"},
    )
    assert order.status_code == 201, order.text
    promo = order.json()["data"]
    assert promo["original_amount_bdt"] == 999.0
    assert promo["discount_bdt"] == 199.8
    assert promo["payable_amount_bdt"] == 799.2
    assert promo["status"] == "pending_payment"

    # Exhausted coupon rejected on second use
    assert (
        await client.post(
            "/api/v1/promotions",
            headers=seller_h,
            json={"listing_id": ad["id"], "plan_code": "boost_3d", "coupon_code": "SAVE20"},
        )
    ).status_code == 422

    # Sandbox activation (other user blocked)
    assert (
        await client.post(f"/api/v1/promotions/{promo['id']}/activate-sandbox", headers=other_h)
    ).status_code == 403
    act = await client.post(f"/api/v1/promotions/{promo['id']}/activate-sandbox", headers=seller_h)
    assert act.status_code == 200
    assert act.json()["data"]["status"] == "active"

    # Listing is transparently marked `is_sponsored = True`
    listing_row = await db.get(Listing, ad["id"])
    assert listing_row is not None and listing_row.is_sponsored is True

    # Admin sees active promotion
    active_list = (await client.get("/api/v1/admin/promotions/active", headers=admin_h)).json()["data"]
    assert len(active_list) == 1

    # Seller cancels -> clears `is_sponsored`
    canc = await client.post(f"/api/v1/promotions/{promo['id']}/cancel", headers=seller_h)
    assert canc.status_code == 200 and canc.json()["data"]["status"] == "cancelled"
    await db.refresh(listing_row)
    assert listing_row.is_sponsored is False

    # Admin override activation writes audit log
    order2 = (
        await client.post(
            "/api/v1/promotions",
            headers=seller_h,
            json={"listing_id": ad["id"], "plan_code": "boost_3d"},
        )
    ).json()["data"]
    adm_act = await client.post(f"/api/v1/admin/promotions/{order2['id']}/activate", headers=admin_h)
    assert adm_act.status_code == 200
    audits = (await db.scalars(select(AuditLog).where(AuditLog.action == "promotion.activate"))).all()
    assert len(audits) == 1

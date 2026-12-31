from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin.models import AuditLog
from tests.conftest import grant_role, register_and_get_headers


async def test_business_store_full_lifecycle_rbac_and_audit(
    client: AsyncClient, db: AsyncSession
) -> None:
    owner_h, _ = await register_and_get_headers(client, email="stowner@example.com", phone="01744440001")
    agent_h, agent_data = await register_and_get_headers(
        client, email="stagent@example.com", phone="01744440002"
    )
    buyer_h, _ = await register_and_get_headers(client, email="stbuyer@example.com", phone="01744440003")
    admin_h, admin_data = await register_and_get_headers(
        client, email="stadmin@example.com", phone="01744440004"
    )
    await grant_role(db, admin_data["user"]["id"], "admin")

    # Create store
    created = await client.post(
        "/api/v1/stores",
        headers=owner_h,
        json={
            "name": "Dhaka Gadgets Hub",
            "business_type": "electronics_shop",
            "description": "Authorized smartphones and laptops in Mirpur.",
            "address": "Mirpur 10, Dhaka",
            "opening_hours": {"sat_thu": "10:00-21:00"},
        },
    )
    assert created.status_code == 201, created.text
    store = created.json()["data"]
    store_id = store["id"]

    # Create an active listing by store owner so it appears on storefront & analytics
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]
    ad = (
        await client.post(
            "/api/v1/listings",
            headers=owner_h,
            json={
                "category_id": mobiles["id"],
                "title": "Samsung Galaxy S24 Store Stock",
                "description": "Brand new official warranty device.",
                "price_bdt": 105000,
                "condition": "new",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    # Multi-branch + team RBAC
    br = await client.post(
        f"/api/v1/stores/{store_id}/branches",
        headers=owner_h,
        json={"name": "Uttara Branch", "address": "Sector 7, Uttara", "is_primary": False},
    )
    assert br.status_code == 201

    # Buyer cannot add members or read leads/analytics
    assert (
        await client.post(
            f"/api/v1/stores/{store_id}/members",
            headers=buyer_h,
            json={"user_id": agent_data["user"]["id"], "role": "sales_agent"},
        )
    ).status_code == 403
    assert (await client.get(f"/api/v1/stores/{store_id}/leads", headers=buyer_h)).status_code == 403
    assert (await client.get(f"/api/v1/stores/{store_id}/analytics", headers=buyer_h)).status_code == 403

    # Owner adds sales_agent
    mem = await client.post(
        f"/api/v1/stores/{store_id}/members",
        headers=owner_h,
        json={"user_id": agent_data["user"]["id"], "role": "sales_agent"},
    )
    assert mem.status_code == 201

    # /stores/me returns store for owner and team member, empty for unrelated buyer
    assert len((await client.get("/api/v1/stores/me", headers=owner_h)).json()["data"]) == 1
    assert len((await client.get("/api/v1/stores/me", headers=agent_h)).json()["data"]) == 1
    assert len((await client.get("/api/v1/stores/me", headers=buyer_h)).json()["data"]) == 0

    # Follow / unfollow
    f1 = await client.post(f"/api/v1/stores/{store_id}/follow", headers=buyer_h)
    assert f1.status_code == 200 and f1.json()["data"]["followers_count"] == 1
    f_dup = await client.post(f"/api/v1/stores/{store_id}/follow", headers=buyer_h)
    assert f_dup.json()["data"]["followers_count"] == 1

    # Reviews (self-review blocked, buyer review + owner reply)
    assert (
        await client.post(f"/api/v1/stores/{store_id}/reviews", headers=owner_h, json={"rating": 5})
    ).status_code == 409
    rev = await client.post(
        f"/api/v1/stores/{store_id}/reviews",
        headers=buyer_h,
        json={"rating": 5, "comment": "Original sealed product and quick delivery!"},
    )
    assert rev.status_code == 201
    assert rev.json()["data"]["store_rating_avg"] == 5.0
    rev_id = rev.json()["data"]["id"]

    rep = await client.post(
        f"/api/v1/stores/{store_id}/reviews/{rev_id}/reply",
        headers=owner_h,
        json={"owner_reply": "Thank you for shopping with Dhaka Gadgets Hub!"},
    )
    assert rep.status_code == 200

    # Lead submission (buyer) & handling (sales_agent)
    lead = (
        await client.post(
            f"/api/v1/stores/{store_id}/leads",
            headers=buyer_h,
            json={
                "listing_id": ad["id"],
                "name": "Karim Hasan",
                "phone": "01711223344",
                "message": "Is EMI available for S24?",
                "source": "listing",
            },
        )
    ).json()["data"]
    leads = (await client.get(f"/api/v1/stores/{store_id}/leads", headers=agent_h)).json()["data"]
    assert len(leads) == 1
    upd = await client.patch(
        f"/api/v1/stores/{store_id}/leads/{lead['id']}",
        headers=agent_h,
        json={"status": "contacted", "assigned_to_id": agent_data["user"]["id"]},
    )
    assert upd.status_code == 200 and upd.json()["data"]["status"] == "contacted"

    # Public storefront includes branch & active listing
    sf = (await client.get(f"/api/v1/stores/{store['slug']}")).json()["data"]
    assert len(sf["branches"]) == 1
    assert len(sf["listings"]) == 1
    assert sf["followers_count"] == 1

    # Store analytics
    an = (await client.get(f"/api/v1/stores/{store_id}/analytics", headers=owner_h)).json()["data"]
    assert an["active_ads"] == 1
    assert an["total_leads"] == 1
    assert an["leads_by_status"]["contacted"] == 1

    # Admin verification + RBAC + audit log
    assert (
        await client.post(
            f"/api/v1/admin/stores/{store_id}/verify",
            headers=owner_h,
            json={"status": "verified"},
        )
    ).status_code == 403
    ver = await client.post(
        f"/api/v1/admin/stores/{store_id}/verify",
        headers=admin_h,
        json={"status": "verified", "note": "Trade license checked"},
    )
    assert ver.status_code == 200 and ver.json()["data"]["is_verified"] is True

    audits = (await db.scalars(select(AuditLog).where(AuditLog.action == "store.verify"))).all()
    assert len(audits) == 1

    # Browse verified stores
    verified = (await client.get("/api/v1/stores?business_type=electronics_shop&verified_only=true")).json()["data"]
    assert len(verified) == 1

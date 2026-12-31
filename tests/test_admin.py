from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import grant_role, register_and_get_headers


async def test_admin_rbac_moderation_users_settings_and_audit_logs(
    client: AsyncClient, db: AsyncSession
) -> None:
    buyer_h, buyer_data = await register_and_get_headers(
        client, full_name="Buyer", email="buyer@example.com", phone="01711110001"
    )
    mod_h, mod_data = await register_and_get_headers(
        client, full_name="Moderator", email="mod@example.com", phone="01711110002"
    )
    admin_h, admin_data = await register_and_get_headers(
        client, full_name="SuperAdmin", email="super@example.com", phone="01711110003"
    )
    await grant_role(db, mod_data["user"]["id"], "content_moderator")
    await grant_role(db, admin_data["user"]["id"], "super_admin")

    # Regular buyer blocked from all admin endpoints
    assert (await client.get("/api/v1/admin/overview", headers=buyer_h)).status_code == 403
    assert (await client.get("/api/v1/admin/audit-logs", headers=buyer_h)).status_code == 403

    # Moderator can see overview, moderation queue, and reports — NOT users or audit logs
    assert (await client.get("/api/v1/admin/overview", headers=mod_h)).status_code == 200
    assert (await client.get("/api/v1/admin/moderation/listings", headers=mod_h)).status_code == 200
    assert (await client.get("/api/v1/admin/users", headers=mod_h)).status_code == 403
    assert (await client.get("/api/v1/admin/audit-logs", headers=mod_h)).status_code == 403

    # Seller posts listing & buyer reports it
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]
    ad_resp = await client.post(
        "/api/v1/listings",
        headers=buyer_h,
        json={
            "category_id": mobiles["id"],
            "title": "Suspicious Phone Listing",
            "description": "Very cheap test listing for moderation.",
            "price_bdt": 1000,
            "condition": "used",
            "area_id": area["id"],
            "submit_for_review": True,
        },
    )
    assert ad_resp.status_code == 201
    ad_id = ad_resp.json()["data"]["id"]

    rep = await client.post(
        f"/api/v1/listings/{ad_id}/report",
        headers=mod_h,
        json={"reason": "Suspicious price"},
    )
    assert rep.status_code == 201
    rep_id = rep.json()["data"]["id"]

    # Moderator removes ad & resolves report -> recorded in audit_logs
    rem = await client.post(
        f"/api/v1/admin/moderation/listings/{ad_id}/decision",
        headers=mod_h,
        json={"decision": "remove", "reason_code": "SCAM_PRICE", "note": "Verified suspicious"},
    )
    assert rem.status_code == 200
    assert rem.json()["data"]["status"] == "removed"
    assert (await client.get("/api/v1/search?q=suspicious")).json()["meta"]["total"] == 0

    res = await client.post(
        f"/api/v1/admin/reports/{rep_id}/resolve",
        headers=mod_h,
        json={"status": "resolved", "note": "Listing removed"},
    )
    assert res.status_code == 200

    # Super admin verifies & suspends buyer (immediately revoking buyer token)
    ver = await client.post(
        f"/api/v1/admin/users/{buyer_data['user']['id']}/verify",
        headers=admin_h,
        json={"is_verified_seller": True},
    )
    assert ver.status_code == 200
    assert ver.json()["data"]["is_verified_seller"] is True

    susp = await client.patch(
        f"/api/v1/admin/users/{buyer_data['user']['id']}/status",
        headers=admin_h,
        json={"status": "suspended", "note": "Fraud check"},
    )
    assert susp.status_code == 200
    assert (await client.get("/api/v1/users/me", headers=buyer_h)).status_code == 401

    # Super admin toggles setting & inspects audit logs
    st = await client.patch(
        "/api/v1/admin/settings/require_ad_pre_moderation",
        headers=admin_h,
        json={"value": True},
    )
    assert st.status_code == 200
    assert st.json()["data"]["value"] is True

    logs = await client.get("/api/v1/admin/audit-logs", headers=admin_h)
    assert logs.status_code == 200
    actions = {entry["action"] for entry in logs.json()["data"]}
    assert "listing.remove" in actions
    assert "report.resolved" in actions
    assert "user.verify" in actions
    assert "user.status.suspended" in actions
    assert "setting.update" in actions

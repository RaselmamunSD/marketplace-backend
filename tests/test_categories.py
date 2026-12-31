from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import grant_role, register_and_get_headers


async def test_category_tree_hides_regulated_and_enforces_rbac(
    client: AsyncClient, db: AsyncSession
) -> None:
    tree = await client.get("/api/v1/categories")
    assert tree.status_code == 200
    slugs = [c["slug"] for c in tree.json()["data"]]
    assert "mobiles" in slugs
    assert "overseas-jobs" not in slugs  # gated behind FEATURE_OVERSEAS_JOBS=false

    attrs = await client.get("/api/v1/categories/smartphones/attributes")
    assert attrs.status_code == 200
    # Subcategory inherits parent Mobiles `storage_gb` attribute
    assert any(a["code"] == "storage_gb" for a in attrs.json()["data"]["attributes"])

    user_h, user_data = await register_and_get_headers(client)
    forbidden = await client.post(
        "/api/v1/categories",
        headers=user_h,
        json={"slug": "pets", "name_en": "Pets", "name_bn": "পোষা প্রাণী"},
    )
    assert forbidden.status_code == 403

    await grant_role(db, user_data["user"]["id"], "admin")
    created = await client.post(
        "/api/v1/categories",
        headers=user_h,
        json={"slug": "pets", "name_en": "Pets", "name_bn": "পোষা প্রাণী"},
    )
    assert created.status_code == 201
    cat_id = created.json()["data"]["id"]

    added_attr = await client.post(
        f"/api/v1/categories/{cat_id}/attributes",
        headers=user_h,
        json={
            "code": "age_months",
            "label_en": "Age (Months)",
            "label_bn": "বয়স (মাস)",
            "field_type": "number",
            "is_required": True,
        },
    )
    assert added_attr.status_code == 201

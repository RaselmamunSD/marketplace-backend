from httpx import AsyncClient

from tests.conftest import register_and_get_headers


async def test_bilingual_search_synonyms_typos_filters_and_geo(client: AsyncClient) -> None:
    seller_h, _ = await register_and_get_headers(client, email="sr@example.com", phone="01777777777")
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    mirpur = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]
    dhanmondi = (await client.get("/api/v1/locations/resolve?lat=23.746&lon=90.374")).json()["data"]["area"]

    a1 = await client.post(
        "/api/v1/listings",
        headers=seller_h,
        json={
            "category_id": mobiles["id"],
            "title": "Apple iPhone 15 Pro Smartphone",
            "description": "Fresh phone in Mirpur 10.",
            "price_bdt": 105000,
            "condition": "used",
            "brand": "Apple",
            "delivery_available": True,
            "area_id": mirpur["id"],
            "attributes": {"storage_gb": "256"},
            "submit_for_review": True,
        },
    )
    a2 = await client.post(
        "/api/v1/listings",
        headers=seller_h,
        json={
            "category_id": mobiles["id"],
            "title": "Samsung Galaxy S23 Phone",
            "description": "Great android mobile in Dhanmondi.",
            "price_bdt": 55000,
            "condition": "used",
            "brand": "Samsung",
            "area_id": dhanmondi["id"],
            "attributes": {"storage_gb": "128"},
            "submit_for_review": True,
        },
    )
    assert a1.status_code == 201 and a2.status_code == 201

    # Bengali synonym query matches English "Smartphone"/"Phone"
    bn = await client.get("/api/v1/search?q=ফোন&lang=bn")
    assert bn.status_code == 200
    assert bn.json()["meta"]["total"] == 2

    # Typo tolerance ("iphne" matches "iPhone")
    typo = await client.get("/api/v1/search?q=iphne")
    assert typo.status_code == 200
    assert typo.json()["meta"]["total"] == 1
    assert typo.json()["data"][0]["brand"] == "Apple"

    # Price + dynamic attribute filter
    filt = await client.get("/api/v1/search?max_price=60000&attr_storage_gb=128")
    assert filt.status_code == 200
    assert filt.json()["meta"]["total"] == 1
    assert filt.json()["data"][0]["brand"] == "Samsung"

    # Radius search near Mirpur 10 (3 km excludes Dhanmondi ~6.8 km away)
    geo = await client.get("/api/v1/search?lat=23.8069&lon=90.3687&radius_km=3&sort=nearest")
    assert geo.status_code == 200
    assert geo.json()["meta"]["total"] == 1
    assert geo.json()["data"][0]["brand"] == "Apple"

    # Autocomplete & trending
    ac = await client.get("/api/v1/search/autocomplete?q=sam")
    assert ac.status_code == 200
    assert len(ac.json()["data"]) == 1

    tr = await client.get("/api/v1/search/trending")
    assert tr.status_code == 200
    assert len(tr.json()["data"]) >= 1

    # Sold listings vanish from default search index
    assert (
        await client.post(f"/api/v1/listings/{a1.json()['data']['id']}/sold", headers=seller_h)
    ).status_code == 200
    after_sold = await client.get("/api/v1/search?q=iphone")
    assert after_sold.json()["meta"]["total"] == 0

    # Saved search CRUD
    saved = await client.post(
        "/api/v1/search/saved",
        headers=seller_h,
        json={"label": "Phones under 60k", "query_params": {"q": "phone", "max_price": 60000}},
    )
    assert saved.status_code == 201
    sid = saved.json()["data"]["id"]
    assert len((await client.get("/api/v1/search/saved", headers=seller_h)).json()["data"]) == 1
    assert (await client.delete(f"/api/v1/search/saved/{sid}", headers=seller_h)).status_code == 200

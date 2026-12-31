from httpx import AsyncClient


async def test_location_hierarchy_and_nearest_resolve(client: AsyncClient) -> None:
    divs = await client.get("/api/v1/locations/divisions")
    assert divs.status_code == 200
    assert len(divs.json()["data"]) == 8

    dhaka = next(d for d in divs.json()["data"] if d["slug"] == "dhaka")
    dists = await client.get(f"/api/v1/locations/divisions/{dhaka['id']}/districts")
    assert dists.status_code == 200
    dhaka_dist = dists.json()["data"][0]

    upazilas = await client.get(f"/api/v1/locations/districts/{dhaka_dist['id']}/upazilas")
    assert upazilas.status_code == 200
    mirpur = upazilas.json()["data"][0]

    areas = await client.get(f"/api/v1/locations/upazilas/{mirpur['id']}/areas")
    assert areas.status_code == 200
    assert any(a["slug"] == "mirpur-10" for a in areas.json()["data"])

    resolved = await client.get("/api/v1/locations/resolve?lat=23.747&lon=90.375")
    assert resolved.status_code == 200
    assert resolved.json()["data"]["area"]["slug"] == "dhanmondi"

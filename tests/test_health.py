from httpx import AsyncClient


async def test_health_and_ready_endpoints(client: AsyncClient) -> None:
    h = await client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.headers.get("x-content-type-options") == "nosniff"
    assert h.headers.get("x-frame-options") == "DENY"
    assert h.headers.get("x-request-id")

    r = await client.get("/ready")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"

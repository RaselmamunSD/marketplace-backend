import asyncio

from httpx import AsyncClient

from app.core.cache import InMemoryCacheBackend, RedisCacheBackend, make_cache_key


class _FakeRedisClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.fail = fail

    async def get(self, key: str):
        if self.fail:
            raise ConnectionError("Redis unreachable")
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int | None = None):
        if self.fail:
            raise ConnectionError("Redis unreachable")
        self.data[key] = value

    async def delete(self, *keys: str) -> int:
        if self.fail:
            raise ConnectionError("Redis unreachable")
        removed = 0
        for k in keys:
            if k in self.data:
                del self.data[k]
                removed += 1
        return removed

    async def scan(self, cursor: int = 0, match: str = "*", count: int = 200):
        if self.fail:
            raise ConnectionError("Redis unreachable")
        prefix = match.rstrip("*")
        keys = [k for k in self.data if k.startswith(prefix)]
        return 0, keys

    async def ping(self) -> bool:
        if self.fail:
            raise ConnectionError("Redis unreachable")
        return True

    async def aclose(self) -> None:
        return None


async def test_memory_cache_ttl_and_prefix_invalidation() -> None:
    cache = InMemoryCacheBackend()
    k1 = make_cache_key("emb:semantic", {"q": "iphone"})
    k2 = make_cache_key("emb:similar", {"id": "1"})
    await cache.set(k1, [{"id": "1"}], ttl_seconds=60)
    await cache.set(k2, [{"id": "2"}], ttl_seconds=1)

    assert await cache.get(k1) == [{"id": "1"}]
    assert await cache.get("missing") is None
    assert await cache.invalidate_prefix("aponbazar:emb:semantic") == 1
    assert await cache.get(k1) is None

    await asyncio.sleep(1.05)
    assert await cache.get(k2) is None
    assert cache.stats()["backend"] == "memory"


async def test_redis_cache_backend_scan_and_graceful_fallback() -> None:
    fake = _FakeRedisClient()
    cache = RedisCacheBackend("redis://unused", client=fake)

    assert await cache.ping() is True
    await cache.set("aponbazar:emb:semantic:a", {"ok": True}, ttl_seconds=60)
    await cache.set("aponbazar:emb:semantic:b", {"ok": True}, ttl_seconds=60)
    await cache.set("aponbazar:other:c", {"keep": True}, ttl_seconds=60)
    assert await cache.get("aponbazar:emb:semantic:a") == {"ok": True}

    deleted = await cache.invalidate_prefix("aponbazar:emb:semantic:")
    assert deleted == 2
    assert await cache.get("aponbazar:other:c") == {"keep": True}

    # Transient Redis outage must degrade gracefully to memory fallback without crashing
    fake.fail = True
    assert await cache.ping() is False
    await cache.set("aponbazar:emb:fallback:1", {"val": 42}, ttl_seconds=60)
    assert await cache.get("aponbazar:emb:fallback:1") == {"val": 42}
    assert cache.stats()["errors"] >= 2
    await cache.close()


async def test_ready_endpoint_reports_cache_status(client: AsyncClient) -> None:
    res = await client.get("/ready")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ready"
    assert "cache_backend" in body
    assert body["cache_ok"] is True

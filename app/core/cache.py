"""Production async cache layer with Redis backend and graceful in-memory fallback.

- Uses `redis.asyncio` when `REDIS_URL` is configured.
- Uses `SCAN` (never `KEYS *`) for safe non-blocking prefix invalidation in production.
- Falls back gracefully to a bounded in-memory TTL dict when Redis is unconfigured or unreachable
  so single-node dev, tests, and transient Redis outages never break marketplace requests.
"""

import hashlib
import json
import logging
import time
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger("aponbazar.cache")

try:
    import redis.asyncio as aioredis
except ImportError:  # pragma: no cover
    aioredis = None


def make_cache_key(prefix: str, payload: dict[str, Any] | str) -> str:
    cfg = get_settings()
    if isinstance(payload, str):
        raw = payload
    else:
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"{cfg.cache_key_prefix}{prefix}:{digest}"


class InMemoryCacheBackend:
    """Bounded single-process TTL cache for local dev, tests, and Redis outage fallback."""

    name = "memory"

    def __init__(self, max_entries: int = 1024) -> None:
        self._store: dict[str, tuple[float, Any]] = {}
        self._max_entries = max_entries
        self.hits = 0
        self.misses = 0

    async def get(self, key: str) -> Any | None:
        entry = self._store.get(key)
        if entry is None:
            self.misses += 1
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            self.misses += 1
            return None
        self.hits += 1
        return value

    async def set(self, key: str, value: Any, ttl_seconds: int = 120) -> None:
        if len(self._store) >= self._max_entries:
            oldest = next(iter(self._store))
            self._store.pop(oldest, None)
        self._store[key] = (time.monotonic() + max(1, ttl_seconds), value)

    async def delete(self, key: str) -> None:
        self._store.pop(key, None)

    async def invalidate_prefix(self, prefix: str) -> int:
        keys = [k for k in self._store if k.startswith(prefix)]
        for k in keys:
            self._store.pop(k, None)
        return len(keys)

    def clear_sync(self, prefix: str | None = None) -> int:
        if prefix is None:
            n = len(self._store)
            self._store.clear()
            return n
        keys = [k for k in self._store if k.startswith(prefix)]
        for k in keys:
            self._store.pop(k, None)
        return len(keys)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        self._store.clear()

    def stats(self) -> dict[str, Any]:
        total = self.hits + self.misses
        return {
            "backend": self.name,
            "entries": len(self._store),
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
        }


class RedisCacheBackend:
    """Async Redis cache with automatic fallback to InMemoryCacheBackend on transient errors."""

    name = "redis"

    def __init__(self, redis_url: str, *, client: Any | None = None) -> None:
        if client is not None:
            self._client = client
        else:
            if aioredis is None:
                raise RuntimeError("redis.asyncio is not installed.")
            self._client = aioredis.from_url(
                redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2.0,
                socket_timeout=2.0,
            )
        self._fallback = InMemoryCacheBackend()
        self.hits = 0
        self.misses = 0
        self.errors = 0

    async def get(self, key: str) -> Any | None:
        try:
            raw = await self._client.get(key)
            if raw is None:
                self.misses += 1
                return None
            self.hits += 1
            return json.loads(raw)
        except Exception as exc:
            self.errors += 1
            logger.warning("Redis GET degraded to memory fallback key=%s err=%s", key, exc)
            return await self._fallback.get(key)

    async def set(self, key: str, value: Any, ttl_seconds: int = 120) -> None:
        payload = json.dumps(value, ensure_ascii=False, default=str)
        try:
            await self._client.set(key, payload, ex=max(1, ttl_seconds))
        except Exception as exc:
            self.errors += 1
            logger.warning("Redis SET degraded to memory fallback key=%s err=%s", key, exc)
            await self._fallback.set(key, value, ttl_seconds=ttl_seconds)

    async def delete(self, key: str) -> None:
        try:
            await self._client.delete(key)
        except Exception as exc:
            self.errors += 1
            logger.warning("Redis DELETE error key=%s err=%s", key, exc)
        await self._fallback.delete(key)

    async def invalidate_prefix(self, prefix: str) -> int:
        deleted = 0
        pattern = f"{prefix}*"
        try:
            cursor = 0
            while True:
                cursor, keys = await self._client.scan(cursor=cursor, match=pattern, count=200)
                if keys:
                    deleted += int(await self._client.delete(*keys))
                if cursor == 0:
                    break
        except Exception as exc:
            self.errors += 1
            logger.warning("Redis SCAN invalidation error prefix=%s err=%s", prefix, exc)
        deleted += await self._fallback.invalidate_prefix(prefix)
        return deleted

    def clear_sync(self, prefix: str | None = None) -> int:
        return self._fallback.clear_sync(prefix)

    async def ping(self) -> bool:
        try:
            return bool(await self._client.ping())
        except Exception:
            return False

    async def close(self) -> None:
        try:
            close_fn = getattr(self._client, "aclose", None) or getattr(self._client, "close", None)
            if close_fn is not None:
                res = close_fn()
                if hasattr(res, "__await__"):
                    await res
        except Exception:
            pass
        await self._fallback.close()

    def stats(self) -> dict[str, Any]:
        total = self.hits + self.misses
        return {
            "backend": self.name,
            "hits": self.hits,
            "misses": self.misses,
            "errors": self.errors,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
        }


CacheBackend = InMemoryCacheBackend | RedisCacheBackend

_cache_instance: CacheBackend | None = None


def get_cache() -> CacheBackend:
    global _cache_instance
    if _cache_instance is None:
        settings = get_settings()
        if settings.redis_url and aioredis is not None:
            try:
                _cache_instance = RedisCacheBackend(settings.redis_url)
                logger.info("Cache initialized with Redis backend.")
            except Exception as exc:
                logger.warning("Failed to initialize Redis cache, using memory fallback: %s", exc)
                _cache_instance = InMemoryCacheBackend()
        else:
            _cache_instance = InMemoryCacheBackend()
    return _cache_instance


def reset_cache(backend: CacheBackend | None = None) -> None:
    global _cache_instance
    _cache_instance = backend


async def dispose_cache() -> None:
    global _cache_instance
    if _cache_instance is not None:
        await _cache_instance.close()
        _cache_instance = None

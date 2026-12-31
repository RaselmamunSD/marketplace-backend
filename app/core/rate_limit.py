import time
from collections import defaultdict, deque

from app.core.exceptions import RateLimitError


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter for single-process dev & tests.

    Production multi-replica deployments should swap in a Redis-backed limiter
    using the same `check(key, limit, window_seconds)` interface.
    """

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_seconds: int) -> tuple[int, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket = self._buckets[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            raise RateLimitError(retry_after=retry_after)
        bucket.append(now)
        remaining = max(0, limit - len(bucket))
        return remaining, window_seconds

    def reset(self) -> None:
        self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()

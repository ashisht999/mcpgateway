"""Token-bucket rate limiting.

Buckets are keyed by an arbitrary string — the gateway uses
``"<principal>:<tool>"`` so limits are tracked per caller and per tool.
"""

from __future__ import annotations

import threading
import time

from .errors import RateLimitedError


class _Bucket:
    """A single token bucket. One token is consumed per request."""

    __slots__ = ("tokens", "capacity", "refill_per_second", "updated_at")

    def __init__(self, capacity: float, refill_per_second: float) -> None:
        self.tokens = float(capacity)
        self.capacity = float(capacity)
        self.refill_per_second = refill_per_second
        self.updated_at = time.monotonic()

    def take(self) -> tuple[bool, float]:
        """Try to consume a token. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        self.tokens = min(
            self.capacity,
            self.tokens + (now - self.updated_at) * self.refill_per_second,
        )
        self.updated_at = now

        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True, 0.0
        return False, (1.0 - self.tokens) / self.refill_per_second


class RateLimiter:
    """A thread-safe collection of token buckets."""

    def __init__(self) -> None:
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def check(self, key: str, per_minute: int) -> None:
        """Consume one token for ``key``, or raise :class:`RateLimitedError`."""
        capacity = max(1, per_minute)
        refill = capacity / 60.0
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None or bucket.capacity != capacity:
                bucket = _Bucket(capacity, refill)
                self._buckets[key] = bucket
            allowed, retry_after = bucket.take()

        if not allowed:
            raise RateLimitedError(
                "rate limit exceeded",
                details={
                    "retry_after_seconds": round(retry_after, 2),
                    "limit_per_minute": capacity,
                },
            )

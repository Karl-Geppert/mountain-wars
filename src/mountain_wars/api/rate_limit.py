"""Simple in-process per-credential rate limiting (M4/M8)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from mountain_wars.services.matches import ServiceError


@dataclass
class _Bucket:
    tokens: float
    last: float


class TokenBucketLimiter:
    def __init__(
        self,
        rate_per_sec: float = 10.0,
        burst: int = 20,
        message: str = "Rate limit exceeded for match credential",
    ) -> None:
        self.rate = rate_per_sec
        self.burst = float(burst)
        self.message = message
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            b = self._buckets.get(key)
            if b is None:
                b = _Bucket(tokens=self.burst, last=now)
                self._buckets[key] = b
            elapsed = max(0.0, now - b.last)
            b.tokens = min(self.burst, b.tokens + elapsed * self.rate)
            b.last = now
            if b.tokens < 1.0:
                raise ServiceError(429, "rate_limit", self.message)
            b.tokens -= 1.0


action_limiter = TokenBucketLimiter(rate_per_sec=10.0, burst=20)
# Spectator map window: 1 req/30s sustained, burst 2 per (spectator token, client IP)
spectator_map_limiter = TokenBucketLimiter(
    rate_per_sec=1.0 / 30.0,
    burst=2,
    message="Spectator map window rate limit exceeded",
)

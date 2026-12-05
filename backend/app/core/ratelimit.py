"""In-memory token-bucket rate limiter.

Good enough for the single-process deployment TradeCore uses (the matching
engine lives in this process, so there is exactly one API instance). A
multi-instance deployment would move this to Redis.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from app.core.errors import RateLimited


@dataclass
class _Bucket:
    tokens: float
    updated: float


class TokenBucketLimiter:
    def __init__(self, rate_per_sec: float, burst: int, max_keys: int = 50_000) -> None:
        self.rate = rate_per_sec
        self.burst = burst
        self.max_keys = max_keys
        self._buckets: dict[str, _Bucket] = {}

    def check(self, key: str, cost: float = 1.0) -> None:
        now = time.monotonic()
        b = self._buckets.get(key)
        if b is None:
            if len(self._buckets) >= self.max_keys:
                self._buckets.clear()  # crude memory bound
            b = self._buckets[key] = _Bucket(tokens=float(self.burst), updated=now)
        b.tokens = min(self.burst, b.tokens + (now - b.updated) * self.rate)
        b.updated = now
        if b.tokens < cost:
            retry = (cost - b.tokens) / self.rate if self.rate > 0 else 60
            raise RateLimited("Too many requests, slow down", headers={"Retry-After": str(max(1, int(retry + 0.999)))})
        b.tokens -= cost

    def reset(self) -> None:
        self._buckets.clear()

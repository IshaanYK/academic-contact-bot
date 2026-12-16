from __future__ import annotations

from collections import defaultdict, deque
import threading
import time
from fastapi import HTTPException, Request, status

from academic_bot.config import get_settings


class SlidingWindowRateLimiter:
    """Lightweight thread-safe per-IP sliding-window rate limiter."""

    def __init__(self, max_per_minute: int = 60) -> None:
        self.max_per_minute = max_per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit_override: int | None = None) -> None:
        limit = limit_override if limit_override is not None else self.max_per_minute
        if limit <= 0:
            return
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please wait a moment and retry.",
                )
            q.append(now)


_limiter = SlidingWindowRateLimiter()


def enforce_rate_limit(request: Request) -> None:
    limit = get_settings().rate_limit_per_minute
    client_ip = (request.client.host if request.client else "") or "local"
    _limiter.check(client_ip, limit_override=limit)

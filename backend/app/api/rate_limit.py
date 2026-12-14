"""Per-IP sliding-window rate limiter and BYOK API key header extraction."""

from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import HTTPException, Request

from app.config import settings


class SlidingWindowRateLimiter:
    """Lightweight thread-safe in-memory per-IP sliding-window limiter."""

    def __init__(self, max_requests: int = 15, window_seconds: int = 3600) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check_and_record(self, key: str) -> None:
        now = time.time()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(bucket[0] + self.window_seconds - now))
                raise HTTPException(
                    status_code=429,
                    detail=(
                        f"Demo LLM quota exceeded ({self.max_requests} requests/hour per IP). "
                        f"Retry in {retry_after}s or provide your own key via X-LLM-API-Key."
                    ),
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter(
    max_requests=settings.rate_limit_requests_per_hour,
    window_seconds=3600,
)


def extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def resolve_api_key_override(request: Request) -> str | None:
    """Read optional BYOK header without logging or persisting it."""
    raw = request.headers.get("X-LLM-API-Key")
    if not raw:
        return None
    stripped = raw.strip()
    return stripped if stripped else None


def enforce_llm_rate_limit(request: Request, api_key_override: str | None = None) -> None:
    """Enforce per-IP LLM quota unless disabled, bypassed in tests, or BYOK key is supplied."""
    if api_key_override:
        return
    if not settings.rate_limit_enabled:
        return
    if getattr(request.app.state, "rate_limit_bypass", False):
        return
    if getattr(request.app.state, "llm_override", None) is not None and getattr(
        request.app.state, "rate_limit_enforce_with_mock", False
    ) is False:
        return
    limiter: SlidingWindowRateLimiter = getattr(request.app.state, "rate_limiter", rate_limiter)
    limiter.check_and_record(extract_client_ip(request))

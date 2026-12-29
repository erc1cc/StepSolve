"""Per-IP rate limits in Redis: a fixed window (a minute, or an hour for AI requests)
per client and route.

Fixed windows let a client send up to twice the limit across a window boundary; for
keeping one visitor from flooding a small server, that is close enough and costs one
INCR per request.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import redis
from fastapi.requests import HTTPConnection

log = logging.getLogger("stepsolve.limits")

WINDOW_S = 60


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    retry_after_s: int


class RateLimiter:
    def __init__(self, client: Any, clock: Callable[[], float] = time.time) -> None:
        self.redis = client
        self.clock = clock

    def check(self, route: str, ip: str, limit: int, window_s: int = WINDOW_S) -> Verdict:
        now = self.clock()
        window = int(now // window_s)
        key = f"rl:{route}:{ip}:{window}"
        try:
            pipe = self.redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_s + 5)
            count = int(pipe.execute()[0])
        except redis.RedisError as exc:  # fail open: a Redis blip shouldn't stop solving
            log.warning("rate limit check failed: %s", exc)
            return Verdict(True, 0)
        if count <= limit:
            return Verdict(True, 0)
        return Verdict(False, max(1, int((window + 1) * window_s - now)))


def client_ip(request: HTTPConnection, behind_cloudfront: bool) -> str:
    """Behind CloudFront the connection comes from CloudFront, which appends the
    viewer's address to X-Forwarded-For. Only that last entry is trustworthy: anything
    before it was sent by the client. Without CloudFront (locally), use the socket."""
    if behind_cloudfront:
        forwarded = request.headers.get("x-forwarded-for", "")
        last = forwarded.rsplit(",", 1)[-1].strip()
        if last:
            return last
    return request.client.host if request.client else "unknown"

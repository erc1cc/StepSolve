"""Readiness checks: is every dependency the API needs reachable right now?"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import psycopg
import redis

WORKER_HEARTBEAT_PREFIX = "worker:heartbeat:"

Check = Callable[[], str | None]
"""A check returns None when healthy, or a short reason when not."""


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def run_checks(checks: dict[str, Check]) -> list[CheckResult]:
    results = []
    for name, check in checks.items():
        try:
            problem = check()
        except Exception as exc:  # a failing dependency must not crash the endpoint
            problem = f"{type(exc).__name__}: {exc}"
        results.append(CheckResult(name, problem is None, problem or "ok"))
    return results


def postgres_check(database_url: str) -> Check:
    def check() -> str | None:
        with psycopg.connect(database_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return None

    return check


def redis_check(client: redis.Redis) -> Check:
    def check() -> str | None:
        return None if client.ping() else "ping failed"

    return check


def workers_check(client: redis.Redis) -> Check:
    """At least one worker has refreshed its heartbeat key recently (the key has a TTL)."""

    def check() -> str | None:
        alive = sum(1 for _ in client.scan_iter(match=f"{WORKER_HEARTBEAT_PREFIX}*", count=100))
        return None if alive > 0 else "no live workers"

    return check

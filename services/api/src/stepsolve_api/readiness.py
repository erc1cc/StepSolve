"""Readiness checks: is every dependency the API needs reachable right now?"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
import redis

from stepsolve_jobs.config import client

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


def queue_check(queue_name: str) -> Check:
    def check() -> str | None:
        client("sqs").get_queue_url(QueueName=queue_name)
        return None

    return check


def table_check(table_name: str) -> Check:
    def check() -> str | None:
        status = client("dynamodb").describe_table(TableName=table_name)["Table"]["TableStatus"]
        return None if status == "ACTIVE" else f"table is {status.lower()}"

    return check


def cached(check: Check, ttl_s: float) -> Check:
    """Reuse a check's last answer for ``ttl_s`` seconds; failures are re-checked at once.
    For checks that cost an AWS request, since readyz is called on every page load."""
    lock = threading.Lock()
    last: list[float] = []

    def wrapped() -> str | None:
        with lock:
            if last and time.monotonic() - last[0] < ttl_s:
                return None
        problem = check()
        if problem is None:
            with lock:
                last[:] = [time.monotonic()]
        return problem

    return wrapped

"""GET /api/status (phase 10): is StepSolve working, and how fast, for anyone to see.

Public, so it only gives rates and times. How many people visit, or how many problems they
ask, stays in `make stats`; a figure resting on fewer than ``ENOUGH`` samples is left out,
since a handful of answers says little and would give the traffic away.

The figures come from the server's own events. A page's events could be made up by anyone,
and nobody should be able to write on this page.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from stepsolve_api.readiness import Check, run_checks
from stepsolve_api.solving import INLINE_WAIT_S, MAX_QUEUE

log = logging.getLogger("stepsolve.api")

ENOUGH = 20
SPEED_DAYS = 7
AI_DAYS = 30  # rarer: only new problems ask the model. Events are kept 30 days.
FRESH_S = 5.0  # one answer serves everyone who asks within this long
FIGURES_FRESH_S = 60.0
PER_MINUTE = 60

# "queued": the API stopped waiting after INLINE_WAIT_S and the page polled for the answer,
# so its real time is longer than the one recorded. It counts, or slow problems would vanish
# from the figures; ``at_least`` marks a time that rests on one.
SPEED = """
    SELECT speed, count(*), percentile_disc(0.5) WITHIN GROUP (ORDER BY ms),
           percentile_disc(0.95) WITHIN GROUP (ORDER BY ms)
    FROM (
        SELECT CASE WHEN data->>'cache' IN ('redis', 'postgres', 'dynamodb')
                    THEN 'cached' ELSE 'new' END AS speed,
               (data->>'ms')::float AS ms
        FROM events
        WHERE name = 'solve' AND data->>'outcome' IN ('ok', 'queued')
              AND at > now() - make_interval(days => %s)
    ) AS answers
    GROUP BY speed
"""
AI = """
    SELECT coalesce(sum((data->>'passed')::int), 0), coalesce(sum((data->>'rejected')::int), 0)
    FROM events WHERE name = 'ai_check' AND at > now() - make_interval(days => %s)
"""

Run = Callable[[str, tuple[Any, ...]], list[tuple[Any, ...]]]
Limited = Callable[[Request, str, int], JSONResponse | None]


def figures(run: Run) -> dict[str, Any]:
    speed: dict[str, Any] = {"cached": None, "new": None}
    counts = {"cached": 0, "new": 0}
    for name, n, p50, p95 in run(SPEED, (SPEED_DAYS,)):
        counts[name] = n
        if n >= ENOUGH:
            speed[name] = {"p50": _time(p50), "p95": _time(p95)}
    answers = sum(counts.values())
    passed, rejected = run(AI, (AI_DAYS,))[0]
    checked = passed + rejected
    return {
        "speed": speed,
        "cache_rate": round(counts["cached"] / answers, 2) if answers >= ENOUGH else None,
        "ai_pass_rate": round(passed / checked, 2) if checked >= ENOUGH else None,
    }


def _time(ms: float) -> dict[str, Any]:
    waited_out = ms >= INLINE_WAIT_S * 1000
    return {"ms": INLINE_WAIT_S * 1000 if waited_out else round(ms, 1), "at_least": waited_out}


NO_FIGURES: dict[str, Any] = {
    "speed": {"cached": None, "new": None},
    "cache_rate": None,
    "ai_pass_rate": None,
}


class Status:
    def __init__(
        self,
        checks: Callable[[], dict[str, Check]],
        waiting: Callable[[], int],
        run: Run | None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.checks = checks
        self.waiting = waiting
        self.run = run
        self.clock = clock
        self._lock = threading.Lock()
        self._last: tuple[float, dict[str, Any]] | None = None
        self._figures: tuple[float, dict[str, Any]] | None = None

    def get(self) -> dict[str, Any]:
        with self._lock:  # a crowd refreshing the page does the work once
            now = self.clock()
            if self._last is None or now - self._last[0] >= FRESH_S:
                self._last = (now, self._work_out(now))
            return self._last[1]

    def _work_out(self, now: float) -> dict[str, Any]:
        # Names and yes/no only: the reasons can hold host names and are for /api/readyz.
        checks = {r.name: r.ok for r in run_checks(self.checks())}
        waiting: int | None = None
        try:
            waiting = self.waiting()
        except Exception as exc:  # noqa: BLE001 - the page says what it can
            log.warning("status: queue depth unavailable: %s", exc)
        return {
            "ok": all(checks.values()),
            "checks": checks,
            "queue": {"waiting": waiting, "full_at": MAX_QUEUE},
            "speed_days": SPEED_DAYS,
            "ai_days": AI_DAYS,
            **self._get_figures(now),
        }

    def _get_figures(self, now: float) -> dict[str, Any]:
        if self._figures is not None and now - self._figures[0] < FIGURES_FRESH_S:
            return self._figures[1]
        if self.run is None:
            return NO_FIGURES
        try:
            found = figures(self.run)
        except Exception as exc:  # noqa: BLE001
            log.warning("status: figures unavailable: %s", exc)
            return NO_FIGURES
        self._figures = (now, found)
        return found


def status_routes(status: Status, limited: Limited) -> APIRouter:
    router = APIRouter()

    @router.get("/api/status", response_model=None)
    def get_status(request: Request) -> dict[str, Any] | JSONResponse:
        """Always 200: /api/readyz is the one that fails when something is down."""
        if (blocked := limited(request, "status", PER_MINUTE)) is not None:
            return blocked
        return status.get()

    return router

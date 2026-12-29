"""GET /api/status: what the public status page shows, and what it must not."""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from services.api.tests.test_solve import FakeJobs
from stepsolve_api.main import create_app
from stepsolve_api.status import FIGURES_FRESH_S, FRESH_S, NO_FIGURES, Status, figures
from stepsolve_jobs.db import Database


def fake_run(speed: list[tuple[Any, ...]], ai: tuple[int, int] = (0, 0)) -> Any:
    return lambda sql, params: [ai] if "ai_check" in sql else speed


def test_says_which_part_is_down_but_not_why() -> None:
    checks = {"redis": lambda: None, "workers": lambda: "no route to host 10.0.0.7"}
    body = TestClient(create_app(checks, jobs=FakeJobs())).get("/api/status").json()
    assert body["ok"] is False
    assert body["checks"] == {"redis": True, "workers": False}
    assert body["queue"] == {"waiting": 3, "full_at": 50}
    assert "10.0.0.7" not in json.dumps(body)


def test_figures() -> None:
    got = figures(fake_run([("cached", 60, 4.04, 9.0), ("new", 20, 310.0, 2004.0)], (30, 10)))
    assert got == {
        "speed": {
            "cached": {
                "p50": {"ms": 4.0, "at_least": False},
                "p95": {"ms": 9.0, "at_least": False},
            },
            "new": {
                "p50": {"ms": 310.0, "at_least": False},
                "p95": {"ms": 2000.0, "at_least": True},
            },
        },
        "cache_rate": 0.75,
        "ai_pass_rate": 0.75,
    }


def test_too_few_samples_are_left_out() -> None:
    assert (
        figures(fake_run([("cached", 10, 4.0, 9.0), ("new", 9, 1.0, 2.0)], (19, 0))) == NO_FIGURES
    )


def test_survives_everything_being_down_and_recovers() -> None:
    now = [0.0]
    down = [True]
    runs: list[str] = []

    def run(sql: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        runs.append(sql)
        if down[0]:
            raise ConnectionError
        return [(40, 0)] if "ai_check" in sql else []

    def waiting() -> int:
        if down[0]:
            raise ConnectionError
        return 0

    status = Status(lambda: {"redis": lambda: None}, waiting, run, clock=lambda: now[0])
    first = status.get()
    assert first["queue"]["waiting"] is None and first["ai_pass_rate"] is None
    down[0] = False
    assert status.get() is first  # still fresh
    now[0] += FRESH_S
    assert status.get()["ai_pass_rate"] == 1 and status.get()["queue"]["waiting"] == 0
    asked = len(runs)
    now[0] += FRESH_S
    status.get()
    assert len(runs) == asked  # the figures are kept for longer
    now[0] += FIGURES_FRESH_S
    status.get()
    assert len(runs) > asked


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs Postgres")
def test_the_queries_on_real_postgres() -> None:
    db = Database(os.environ["TEST_DATABASE_URL"])
    db.migrate()
    rows = [("solve", 0, {"outcome": "ok", "cache": "redis", "ms": n}) for n in range(1, 101)]
    rows += [("solve", 0, {"outcome": "ok", "cache": "solved", "ms": 500}) for _ in range(90)]
    rows += [("solve", 0, {"outcome": "queued", "ms": 2003.5}) for _ in range(10)]
    rows += [
        ("solve", 0, {"outcome": "parse", "ms": 1}),  # not an answer
        ("solve", 8, {"outcome": "ok", "cache": "redis", "ms": 9999}),  # too old
        ("ai_check", 10, {"kind": "limit", "passed": 15, "rejected": 5}),
        ("ai_check", 31, {"kind": "limit", "passed": 0, "rejected": 99}),
    ]
    # A table of this test's own hides the real one, and goes with the connection.
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as conn:
        conn.execute("CREATE TEMP TABLE events (LIKE public.events)")
        for name, days, data in rows:
            conn.execute(
                "INSERT INTO events (id, at, name, data)"
                " VALUES (%s, now() - make_interval(days => %s), %s, %s::jsonb)",
                (uuid.uuid4(), days, name, json.dumps(data)),
            )
        got = figures(lambda sql, params: conn.execute(sql, params).fetchall())
    assert got["speed"]["cached"]["p50"]["ms"] == 50 and got["speed"]["cached"]["p95"]["ms"] == 95
    assert got["speed"]["new"]["p50"] == {"ms": 500, "at_least": False}
    assert got["speed"]["new"]["p95"] == {"ms": 2000, "at_least": True}
    assert got["cache_rate"] == 0.5 and got["ai_pass_rate"] == 0.75

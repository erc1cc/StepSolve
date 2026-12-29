"""Totals over some days of events. The nightly job runs these over one day and keeps the
result in ``daily_stats``; the report runs the same queries over a whole week.

Counting starts from the page's own events ("ask", "walk"), so the smoke test that solves a
problem after every deploy is not counted as a student. It does show up in "solves", which is
what the server did.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import duckdb

from stepsolve_analytics.files import connect, quoted

CACHED = "cache IN ('redis', 'postgres', 'dynamodb')"
SPEED = "CASE WHEN " + CACHED + " THEN 'cached' ELSE 'new' END"

# metric, label, value, which events
TOTALS: tuple[tuple[str, str, str, str], ...] = (
    ("visits", "''", "count(DISTINCT visit)", "visit IS NOT NULL"),
    ("asks", "''", "count(*)", "name = 'ask'"),
    ("ask_outcome", "outcome", "count(*)", "name = 'ask'"),
    ("ask_kind", "kind", "count(*)", "name = 'ask' AND kind IS NOT NULL"),
    ("ask_input", "input", "count(*)", "name = 'ask'"),
    ("ask_edited", "input", "count(*)", "name = 'ask' AND edited"),
    ("answer_ms_p50", SPEED, "quantile_cont(ms, 0.5)", "name = 'ask' AND outcome = 'ok'"),
    ("answer_ms_p95", SPEED, "quantile_cont(ms, 0.95)", "name = 'ask' AND outcome = 'ok'"),
    # How often each way of reading a problem found one, and how long it took.
    ("read", "input", "count(*)", "name = 'read'"),
    ("read_ok", "input", "count(*)", "name = 'read' AND outcome = 'ok'"),
    ("read_ms_p50", "input", "quantile_cont(ms, 0.5)", "name = 'read' AND outcome = 'ok'"),
    # Methods: shown (the first one is, without a click), used (past the first step, or all
    # steps shown), finished (one step at a time, to the last).
    ("method_shown", "method", "count(*)", "name = 'walk'"),
    ("method_used", "method", "count(*)", "name = 'walk' AND (mode = 'all' OR reached > 1)"),
    ("method_stepped", "method", "count(*)", "name = 'walk' AND mode = 'step' AND reached > 1"),
    (
        "method_finished", "method", "count(*)",
        "name = 'walk' AND mode = 'step' AND reached > 1 AND reached >= steps",
    ),
    ("ai_passed", "''", "sum(passed)", "name = 'ai_check'"),
    ("ai_rejected", "''", "sum(rejected)", "name = 'ai_check'"),
    # The server's side
    ("solves", "''", "count(*)", "name = 'solve'"),
    ("solves_cached", "''", "count(*)", f"name = 'solve' AND {CACHED}"),
    ("solve_outcome", "outcome", "count(*)", "name = 'solve'"),
    ("jobs", "''", "count(*)", "name = 'job'"),
    ("jobs_failed", "''", "count(*)", "name = 'job' AND outcome <> 'ok'"),
    ("job_ms_p50", "''", "quantile_cont(ms, 0.5)", "name = 'job'"),
    ("job_ms_p95", "''", "quantile_cont(ms, 0.95)", "name = 'job'"),
)  # fmt: skip

Stats = dict[tuple[str, str], float]


def open_days(files: Iterable[Path]) -> duckdb.DuckDBPyConnection:
    """A connection whose ``events`` view is these Parquet files."""
    con = connect()
    listed = ", ".join(quoted(f) for f in files)
    con.execute(f"CREATE VIEW events AS SELECT * FROM read_parquet([{listed}])")  # noqa: S608
    return con


def totals(con: duckdb.DuckDBPyConnection) -> Stats:
    """{(metric, label): value}. Nothing to count means no entry, not a zero."""
    out: Stats = {}
    for metric, label, value, where in TOTALS:
        rows = con.execute(
            f"SELECT coalesce({label}, 'other'), {value} FROM events"  # noqa: S608 - our own SQL
            f" WHERE {where} GROUP BY 1"
        ).fetchall()
        for name, number in rows:
            if number is not None:
                out[(metric, str(name))] = float(number)
    return out

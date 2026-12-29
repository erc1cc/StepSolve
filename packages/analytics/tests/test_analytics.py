"""Events to Parquet to totals: the SQL's answers against the same sums done in plain Python."""

from __future__ import annotations

import os
import random
import statistics
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stepsolve_analytics.demo import day_of_events, write_csv, write_days
from stepsolve_analytics.files import COLUMNS, FolderArchive, S3Archive, csv_to_parquet, key
from stepsolve_analytics.nightly import KEEP_DAYS, archive_day, nightly, prune, waiting_days
from stepsolve_analytics.report import report
from stepsolve_analytics.rollup import open_days, totals
from stepsolve_jobs.db import Database
from stepsolve_jobs.events import SCHEMA, save

URL = os.environ.get("TEST_DATABASE_URL")
DAY = date(2026, 12, 28)
Totals = dict[tuple[str, str], float]


def parquet_of(events: list[dict[str, Any]], folder: Path) -> Path:
    folder.mkdir(exist_ok=True)
    write_csv(events, folder / "e.csv")
    assert csv_to_parquet(folder / "e.csv", folder / "e.parquet") == len(events)
    return folder / "e.parquet"


def expected(events: list[dict[str, Any]]) -> Totals:
    def of(name: str) -> list[dict[str, Any]]:
        return [e["data"] for e in events if e["name"] == name]

    asks, reads, walks = of("ask"), of("read"), of("walk")
    solves, jobs, checks = of("solve"), of("job"), of("ai_check")
    out: Totals = {
        ("visits", ""): len({e["visit"] for e in events if e["visit"]}),
        ("asks", ""): len(asks),
        ("solves", ""): len(solves),
        ("solves_cached", ""): sum(s["cache"] == "redis" for s in solves),
        ("jobs", ""): len(jobs),
        ("ai_passed", ""): sum(c["passed"] for c in checks),
        ("ai_rejected", ""): sum(c["rejected"] for c in checks),
        ("job_ms_p50", ""): statistics.median(j["ms"] for j in jobs),
    }
    used = [w for w in walks if w["mode"] == "all" or w["reached"] > 1]
    stepped = [w for w in walks if w["mode"] == "step" and w["reached"] > 1]
    counted = {
        "ask_kind": Counter(a["kind"] for a in asks),
        "ask_input": Counter(a["input"] for a in asks),
        "ask_edited": Counter(a["input"] for a in asks if a["edited"]),
        "read": Counter(r["input"] for r in reads),
        "read_ok": Counter(r["input"] for r in reads if r["outcome"] == "ok"),
        "method_shown": Counter(w["method"] for w in walks),
        "method_used": Counter(w["method"] for w in used),
        "method_stepped": Counter(w["method"] for w in stepped),
        "method_finished": Counter(w["method"] for w in stepped if w["reached"] == w["steps"]),
    }
    for metric, counts in counted.items():
        out |= {(metric, label): n for label, n in counts.items()}
    for label, cache in (("cached", "redis"), ("new", "solved")):
        times = [a["ms"] for a in asks if a["cache"] == cache]
        if times:
            out[("answer_ms_p50", label)] = statistics.median(times)
    return out


def assert_totals(got: Totals, events: list[dict[str, Any]]) -> None:
    want = expected(events)
    assert {k: got.get(k, 0) for k in want} == pytest.approx(want)


def test_totals_match_plain_python(tmp_path: Path) -> None:
    events = day_of_events(DAY, visits=120)
    assert len(events) > 500
    with open_days([parquet_of(events, tmp_path)]) as con:
        assert_totals(totals(con), events)


def test_a_week_is_totalled_as_one_and_no_events_is_fine(tmp_path: Path) -> None:
    one, two = day_of_events(DAY, 10), day_of_events(DAY - timedelta(days=1), 15)
    files = [parquet_of(one, tmp_path / "1"), parquet_of(two, tmp_path / "2")]
    with open_days(files) as con:
        assert_totals(totals(con), one + two)
    with open_days([parquet_of([], tmp_path / "3")]) as con:
        assert totals(con) == {}


def test_every_field_has_a_column() -> None:
    assert {field for fields in SCHEMA.values() for field in fields} <= set(COLUMNS)


def test_the_report(tmp_path: Path) -> None:
    write_days(tmp_path, DAY, 3)
    text = report(tmp_path, DAY, 7)
    days = [day_of_events(DAY - timedelta(days=n), 8 + (n * 5) % 11) for n in range(3)]
    asks = sum(e["name"] == "ask" for events in days for e in events)
    assert f"{asks} problems asked" in text
    assert "3 of the last 7 days" in text and "by parts" in text
    assert "No statistics yet" in report(tmp_path / "none", DAY, 7)


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.downloads: list[str] = []

    def upload_file(self, path: str, bucket: str, name: str) -> None:
        self.objects[name] = Path(path).read_bytes()

    def get_paginator(self, _: str) -> FakeS3:
        return self

    def paginate(self, Bucket: str, Prefix: str) -> list[dict[str, Any]]:  # noqa: N803
        found = [k for k in self.objects if k.startswith(Prefix)]
        return [{"Contents": [{"Key": k, "Size": len(self.objects[k])} for k in found]}, {}]

    def download_file(self, bucket: str, name: str, path: str) -> None:
        self.downloads.append(name)
        Path(path).write_bytes(self.objects[name])


def test_s3_round_trip_copies_each_day_once(tmp_path: Path) -> None:
    s3 = FakeS3()
    archive = S3Archive(s3, "b")
    file = parquet_of(day_of_events(DAY, 5), tmp_path / "in")
    for n in range(4):
        archive.put(DAY - timedelta(days=n), file)
    s3.objects["analytics/events/day=../../evil/events.parquet"] = b"x"
    out = tmp_path / "out"
    for _ in range(2):
        assert archive.fetch(out, DAY - timedelta(days=1)) == 2
    assert s3.downloads == [key(DAY), key(DAY - timedelta(days=1))]
    assert (out / key(DAY)).read_bytes() == file.read_bytes()


# -- with a real Postgres -------------------------------------------------------------------


@pytest.fixture
def db() -> Iterator[tuple[Database, date]]:
    """Postgres, and three past days of its own for the test to fill."""
    if not URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    made = Database(URL)
    made.migrate()
    day = date(1990, 1, 1) + timedelta(days=random.randrange(9000))  # noqa: S311
    end = day + timedelta(days=3)
    yield made, day
    made.run("DELETE FROM events WHERE at >= %s AND at < %s", (day, end))
    made.run("DELETE FROM analytics_days WHERE day >= %s AND day < %s", (day, end))


def store(db: Database, events: list[dict[str, Any]]) -> None:
    save(db, [{**e, "at": e["at"].isoformat()} for e in events])


def saved_stats(db: Database, day: date) -> Totals:
    rows = db.run("SELECT metric, label, value FROM daily_stats WHERE day = %s", (day,))
    return {(metric, label): value for metric, label, value in rows}


def test_a_night(db: tuple[Database, date], tmp_path: Path) -> None:
    base, day = db
    today = day + timedelta(days=1)
    events = day_of_events(day, 12)
    # The last instant of the day, and the first of the next: each to its own.
    midnight = datetime.combine(today, datetime.min.time(), UTC)
    last, first = day_of_events(today, 1, seed="edge")[:2]
    last["at"], first["at"] = midnight - timedelta(microseconds=1), midnight
    store(base, [*events, last, first])
    waiting = waiting_days(base, today)
    assert day in waiting and today not in waiting

    archive = FolderArchive(tmp_path)
    count, _ = archive_day(base, archive, day)
    assert count == len(events) + 1
    stats = saved_stats(base, day)
    assert_totals(stats, [*events, last])
    assert day not in waiting_days(base, today)

    # Running it again changes nothing.
    assert archive_day(base, archive, day)[0] == count
    assert saved_stats(base, day) == stats


def test_only_archived_events_are_deleted(db: tuple[Database, date], tmp_path: Path) -> None:
    base, day = db
    unarchived = day + timedelta(days=1)
    store(base, day_of_events(day, 3) + day_of_events(unarchived, 3))
    archive_day(base, FolderArchive(tmp_path), day)

    def left(d: date) -> int:
        rows = base.run(
            "SELECT count(*) FROM events WHERE (at AT TIME ZONE 'UTC')::date = %s", (d,)
        )
        return int(rows[0][0])

    prune(base, day + timedelta(days=KEEP_DAYS))
    assert left(day) > 0  # not old enough yet
    prune(base, day + timedelta(days=KEEP_DAYS + 2))
    assert left(day) == 0 and left(unarchived) > 0


def test_a_day_that_fails_is_tried_again(db: tuple[Database, date], tmp_path: Path) -> None:
    base, day = db
    after = day + timedelta(days=1)
    store(base, day_of_events(day, 2) + day_of_events(after, 2))
    real = FolderArchive(tmp_path)

    class Flaky:
        def put(self, d: date, parquet: Path) -> str:
            if d == day:
                raise OSError("S3 is away")
            return real.put(d, parquet)

    today = day + timedelta(days=2)
    with pytest.raises(SystemExit):
        nightly(base, Flaky(), today)
    waiting = waiting_days(base, today)
    assert day in waiting and after not in waiting
    assert saved_stats(base, day) == {} and saved_stats(base, after)

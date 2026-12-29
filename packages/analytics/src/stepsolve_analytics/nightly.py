"""The nightly job: each finished day of events -> one Parquet file -> daily totals.

    python -m stepsolve_analytics.nightly

For every UTC day before today that isn't archived yet, so a night the server was off is
made up the next time. Each day: write the file, total *the file* (so the totals prove it is
readable and complete), then store the totals and mark the day done in one transaction.
Running a day again replaces its file and totals, and nothing is counted twice.

Events stay in Postgres for KEEP_DAYS, and are deleted only once their day is archived.
"""

from __future__ import annotations

import argparse
import logging
import os
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from stepsolve_analytics.files import (
    COLUMNS,
    OWN,
    Archive,
    FolderArchive,
    S3Archive,
    csv_to_parquet,
)
from stepsolve_analytics.rollup import Stats, open_days, totals
from stepsolve_jobs.db import Database

log = logging.getLogger("stepsolve.analytics")

KEEP_DAYS = 30


def waiting_days(db: Database, today: date) -> list[date]:
    rows = db.run(
        "SELECT DISTINCT (at AT TIME ZONE 'UTC')::date AS day FROM events e"
        " WHERE at < %s AND NOT EXISTS (SELECT 1 FROM analytics_days d"
        "  WHERE d.day = (e.at AT TIME ZONE 'UTC')::date) ORDER BY day",
        (datetime.combine(today, datetime.min.time(), UTC),),
    )
    return [row[0] for row in rows]


def export(db: Database, day: date, csv: Path) -> None:
    fields = [c if c in OWN else f"data->>'{c}' AS \"{c}\"" for c in COLUMNS]
    start = datetime.combine(day, datetime.min.time(), UTC)
    with db.transaction() as conn, csv.open("wb") as out:
        conn.execute("SET LOCAL TimeZone = 'UTC'")
        with conn.cursor().copy(
            f"COPY (SELECT {', '.join(fields)} FROM events"  # noqa: S608 - our own column names
            " WHERE at >= %s AND at < %s) TO STDOUT (FORMAT csv, HEADER)",
            (start, start + timedelta(days=1)),
        ) as copy:
            for block in copy:
                out.write(block)


def archive_day(db: Database, archive: Archive, day: date) -> tuple[int, Stats]:
    with tempfile.TemporaryDirectory() as tmp:
        csv, parquet = Path(tmp) / "events.csv", Path(tmp) / "events.parquet"
        export(db, day, csv)
        count = csv_to_parquet(csv, parquet)
        with open_days([parquet]) as con:
            stats = totals(con)
        where = archive.put(day, parquet)
    with db.transaction() as conn:
        conn.execute("DELETE FROM analytics_days WHERE day = %s", (day,))  # and its stats
        conn.execute("INSERT INTO analytics_days (day, events) VALUES (%s, %s)", (day, count))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO daily_stats (day, metric, label, value) VALUES (%s, %s, %s, %s)",
                [(day, metric, label, value) for (metric, label), value in stats.items()],
            )
    log.info("%s: %d events, %d totals -> %s", day, count, len(stats), where)
    return count, stats


def prune(db: Database, today: date) -> int:
    before = datetime.combine(today - timedelta(days=KEEP_DAYS), datetime.min.time(), UTC)
    rows = db.run(
        "WITH gone AS (DELETE FROM events e WHERE at < %s AND EXISTS"
        " (SELECT 1 FROM analytics_days d WHERE d.day = (e.at AT TIME ZONE 'UTC')::date)"
        " RETURNING 1) SELECT count(*) FROM gone",
        (before,),
    )
    return int(rows[0][0])


def nightly(db: Database, archive: Archive, today: date) -> int:
    """Returns the number of days archived. A day that fails doesn't stop the others."""
    done, failed = 0, []
    for day in waiting_days(db, today):
        try:
            archive_day(db, archive, day)
            done += 1
        except Exception:
            log.exception("%s could not be archived; it will be tried again", day)
            failed.append(day)
    if removed := prune(db, today):
        log.info("%d events older than %d days removed from Postgres", removed, KEEP_DAYS)
    if failed:
        raise SystemExit(f"{len(failed)} day(s) not archived")
    return done


def archive_from_env() -> Archive:
    if folder := os.environ.get("ANALYTICS_DIR"):
        return FolderArchive(Path(folder))
    import boto3  # noqa: PLC0415 - not needed for a folder

    return S3Archive(boto3.client("s3"), os.environ["OPS_BUCKET"])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(description="Archive and total finished days of usage events.")
    ap.add_argument(
        "--with-today", action="store_true", help="count today as finished (local use only)"
    )
    args = ap.parse_args()
    db = Database(os.environ["DATABASE_URL"], connect_timeout=10)
    db.migrate()
    today = datetime.now(UTC).date()
    archive = archive_from_env()
    done = nightly(db, archive, today)
    if args.with_today:
        archive_day(db, archive, today)
        # Not finished after all: leave it for the next night.
        db.run("DELETE FROM analytics_days WHERE day = %s", (today,))
    log.info("%d day(s) archived", done)


if __name__ == "__main__":
    main()

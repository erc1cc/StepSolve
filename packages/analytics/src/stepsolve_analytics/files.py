"""A day of events as one Parquet file, and where those files are kept."""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import duckdb

PREFIX = "analytics/events/"
MEMORY = "96MB"  # the server has 1 GiB for everything

# One wide table: an event leaves the columns it doesn't use empty.
COLUMNS = {
    "id": "UUID",
    "at": "TIMESTAMPTZ",
    "name": "VARCHAR",
    "visit": "UUID",
    "kind": "VARCHAR",
    "input": "VARCHAR",
    "outcome": "VARCHAR",
    "cache": "VARCHAR",
    "method": "VARCHAR",
    "mode": "VARCHAR",
    "edited": "BOOLEAN",
    "count": "INTEGER",
    "reached": "INTEGER",
    "steps": "INTEGER",
    "passed": "INTEGER",
    "rejected": "INTEGER",
    "ms": "DOUBLE",
}
OWN = ("id", "at", "name", "visit")  # columns of the events table; the rest are in ``data``


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(config={"memory_limit": MEMORY, "threads": 1})
    con.execute("SET TimeZone = 'UTC'")
    return con


def quoted(path: Path | str) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def csv_to_parquet(csv: Path, parquet: Path) -> int:
    """Returns the number of events written."""
    types = ", ".join(f"'{name}': '{kind}'" for name, kind in COLUMNS.items())
    with connect() as con:
        con.execute(
            f"COPY (SELECT * FROM read_csv({quoted(csv)}, header = true,"  # noqa: S608
            f' columns = {{{types}}}) ORDER BY "at", id)'
            f" TO {quoted(parquet)} (FORMAT parquet, COMPRESSION zstd)"
        )
        row = con.execute(f"SELECT count(*) FROM {quoted(parquet)}").fetchone()  # noqa: S608
    return int(row[0]) if row else 0


def key(day: date) -> str:
    return f"{PREFIX}day={day.isoformat()}/events.parquet"


class Archive(Protocol):
    def put(self, day: date, parquet: Path) -> str: ...


class FolderArchive:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def put(self, day: date, parquet: Path) -> str:
        target = self.folder / key(day)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(parquet, target)
        return str(target)


class S3Archive:
    def __init__(self, s3: Any, bucket: str) -> None:
        self.s3 = s3
        self.bucket = bucket

    def put(self, day: date, parquet: Path) -> str:
        self.s3.upload_file(str(parquet), self.bucket, key(day))
        return f"s3://{self.bucket}/{key(day)}"

    def fetch(self, folder: Path, since: date) -> int:
        """Copy the days from ``since`` on into ``folder``; those already there are skipped
        unless their size changed. Returns how many days there are."""
        days = 0
        for page in self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=PREFIX
        ):
            for item in page.get("Contents", []):
                day = item["Key"].removeprefix(PREFIX).split("/")[0].removeprefix("day=")
                try:
                    if date.fromisoformat(day) < since:
                        continue
                except ValueError:
                    continue
                days += 1
                target = folder / key(date.fromisoformat(day))
                if target.exists() and target.stat().st_size == item["Size"]:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                self.s3.download_file(self.bucket, item["Key"], str(target))
        return days

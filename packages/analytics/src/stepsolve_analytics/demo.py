"""Made-up events, for trying the report and testing the totals. Seeded: the same every time."""

from __future__ import annotations

import csv
import random
import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from stepsolve_analytics.files import COLUMNS, FolderArchive, csv_to_parquet
from stepsolve_jobs.events import clean

METHODS = {
    "indefinite_integral": ["by_parts", "u_substitution", "basic"],
    "derivative": ["product_rule", "chain_rule"],
    "limit": ["factor_and_cancel", "lhopital"],
    "system": ["elimination", "substitution", "cramers_rule"],
}


def day_of_events(day: date, visits: int, seed: str = "demo") -> list[dict[str, Any]]:
    rng = random.Random(f"{seed}-{day}")  # noqa: S311 - made-up data, not secrets
    out: list[dict[str, Any]] = []
    midnight = datetime.combine(day, datetime.min.time(), UTC)

    def add(name: str, at: datetime, visit: str | None, **data: Any) -> None:
        made = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        row = {"id": made, "at": at, "name": name, "visit": visit, "data": clean(name, data)}
        out.append(row)

    for _ in range(visits):
        visit = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        at = midnight + timedelta(seconds=rng.uniform(0, 80_000))
        for _ in range(rng.randint(1, 4)):
            at += timedelta(seconds=rng.uniform(20, 600))
            kind = rng.choice(list(METHODS))
            way = rng.choices(["typed", "picture", "phone", "voice", "example"], [6, 3, 1, 1, 2])[0]
            if way in ("picture", "phone", "voice"):
                found = rng.random() < 0.85
                add(
                    "read", at, None, input=way, ms=rng.uniform(900, 3000), count=int(found),
                    outcome="ok" if found else "nothing_found",
                )  # fmt: skip
                if not found:
                    continue
            cache = rng.choices(["solved", "redis"], [2, 1])[0]
            ms = rng.uniform(30, 120) if cache == "redis" else rng.uniform(200, 1800)
            add("solve", at, None, kind=kind, outcome="ok", cache=cache, ms=ms)
            if cache == "solved":
                add("job", at, None, kind=kind, outcome="ok", count=2, ms=ms * 0.8)
                add(
                    "ai_check", at, None, kind=kind, passed=rng.randint(0, 2),
                    rejected=rng.randint(0, 1),
                )  # fmt: skip
            read = way in ("picture", "phone", "voice")
            add(
                "ask", at, visit, input=way, edited=read and rng.random() < 0.2, kind=kind,
                outcome="ok", cache=cache, ms=ms + 60,
            )  # fmt: skip
            for method in METHODS[kind][: rng.randint(1, 2)]:
                steps = rng.randint(3, 6)
                mode = rng.choices(["step", "all"], [4, 1])[0]
                reached = steps if mode == "all" or rng.random() < 0.5 else rng.randint(1, steps)
                add(
                    "walk", at + timedelta(seconds=30), visit, kind=kind, method=method,
                    mode=mode, reached=reached, steps=steps,
                )  # fmt: skip
    return out


def write_csv(events: Iterable[dict[str, Any]], path: Path) -> None:
    with path.open("w", newline="") as f:
        out = csv.DictWriter(f, COLUMNS)
        out.writeheader()
        for e in events:
            row = {**e["data"], **{k: v for k, v in e.items() if k != "data"}}
            out.writerow({**row, "at": e["at"].isoformat()})


def write_days(folder: Path, last: date, days: int) -> None:
    archive = FolderArchive(folder)
    for n in range(days):
        day = last - timedelta(days=n)
        sheet, parquet = folder / "day.csv", folder / "day.parquet"
        write_csv(day_of_events(day, visits=8 + (n * 5) % 11), sheet)
        csv_to_parquet(sheet, parquet)
        archive.put(day, parquet)

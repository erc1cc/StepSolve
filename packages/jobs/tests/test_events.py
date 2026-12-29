"""Usage events: only listed values get in, and recording never hurts the caller."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

import pytest

from stepsolve_core import parse
from stepsolve_core.canonical import classify
from stepsolve_jobs.db import Database
from stepsolve_jobs.events import KINDS, Recorder, clean, event, save, save_one

URL = os.environ.get("TEST_DATABASE_URL")
GOLDEN = Path(__file__).resolve().parents[3] / "golden/typed.json"


class FakeDb:
    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.batches: list[list[dict[str, Any]]] = []

    def run(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if self.failures:
            self.failures -= 1
            raise OSError("postgres is away")
        self.batches.append(json.loads(params[0]))
        return []


def test_a_problem_can_not_be_recorded() -> None:
    problem = r"\int private\,dx"
    sent = {"kind": problem, "outcome": "ok", "latex": problem, "ip": "1.2.3.4", "ms": 12.34}
    assert clean("solve", sent) == {"kind": "other", "outcome": "ok", "ms": 12.3}
    with pytest.raises(ValueError, match="method id"):
        clean("walk", {"method": problem})


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("login", {}),
        ("ask", {"edited": "yes"}),
        ("ask", {"ms": -1}),
        ("ask", {"ms": True}),
        ("ask", {"ms": float("nan")}),
        ("walk", {"reached": 101}),
        ("walk", {"method": "x" * 41}),
    ],
)
def test_bad_values_are_refused(name: str, data: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        clean(name, data)


def test_every_golden_kind_is_listed() -> None:
    cases = json.loads(GOLDEN.read_text())["cases"]
    assert {classify(parse(c["input"])) for c in cases} <= KINDS


def test_the_recorder_batches_retries_and_survives() -> None:
    db = FakeDb(failures=1)
    recorder = Recorder(db, every_s=0.01)
    for n in range(3):
        recorder.record("job", count=n)
    recorder.record("nonsense")  # logged, not raised
    recorder.record("job", count=-5)
    recorder.close()
    saved = [e for batch in db.batches for e in batch]
    assert [e["data"]["count"] for e in saved] == [0, 1, 2]
    assert len({e["id"] for e in saved}) == 3

    down = Recorder(FakeDb(failures=1000), every_s=0.001, capacity=2)
    for _ in range(10):
        down.record("job")  # full, and nowhere to put them: still no exception
    down.close()
    save_one(FakeDb(failures=1), "job", kind="limit")


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")
def test_saving_twice_stores_once() -> None:
    assert URL
    db = Database(URL)
    db.migrate()
    visit = str(uuid.uuid4())
    made = [event("ask", {"input": "voice", "edited": True}, visit), event("job", {"ms": 1})]
    ids = [e["id"] for e in made]
    save(db, made)
    save(db, made)
    rows = db.run("SELECT data FROM events WHERE id = ANY(%s::uuid[])", (ids,))
    assert len(rows) == 2 and ({"input": "voice", "edited": True},) in rows
    db.run("DELETE FROM events WHERE id = ANY(%s::uuid[])", (ids,))

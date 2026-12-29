"""What the API records about its use, and what it takes from the page."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from services.api.tests.test_solve import OK, SOLVED, FakeJobs
from stepsolve_api.main import create_app
from stepsolve_api.solving import Busy
from stepsolve_jobs.contract import Answer

VISIT = str(uuid.uuid4())
WALK = {"name": "walk", "kind": "limit", "method": "lhopital", "mode": "step", "reached": 2}


class Seen:
    def __init__(self) -> None:
        self.events: list[tuple[str, str | None, dict[str, Any]]] = []

    def record(self, name: str, visit: str | None = None, **data: Any) -> None:
        self.events.append((name, visit, data))


def app(result: Any = None, source: str = "solved") -> tuple[TestClient, Seen]:
    seen = Seen()
    return TestClient(create_app(OK, jobs=FakeJobs(result, source), events=seen)), seen


SOLVES: list[tuple[str, Any, str, dict[str, Any]]] = [
    (r"\int x^2", None, "solved", {"outcome": "parse"}),
    (
        r"\frac{d}{dx} x^2",
        Answer(True, SOLVED, None, 1.0),
        "redis",
        {"outcome": "ok", "kind": "derivative", "cache": "redis"},
    ),
    ("x+1=2", None, "queued", {"outcome": "queued", "kind": "equation"}),
    (
        "x+1=2",
        Answer(False, None, "timeout", 9.0),
        "solved",
        {"outcome": "timeout", "kind": "equation", "cache": "solved"},
    ),
    ("x+1=2", Busy(), "solved", {"outcome": "busy", "kind": "equation"}),
]


@pytest.mark.parametrize(("latex", "result", "source", "want"), SOLVES)
def test_each_solve_is_noted_without_the_problem(
    latex: str, result: Any, source: str, want: dict[str, Any]
) -> None:
    client, seen = app(result, source)
    client.post("/api/solve", json={"latex": latex})
    ((name, visit, data),) = seen.events
    assert name == "solve" and visit is None and data.pop("ms") >= 0
    assert data == want


def test_the_page_reports_in_batches() -> None:
    client, seen = app()
    events = [WALK, {"name": "solve", "ms": 1}, {**WALK, "method": "NOT AN ID"}, "junk", WALK]
    resp = client.post("/api/events", json={"visit": VISIT, "events": events})
    assert resp.status_code == 204 and resp.content == b""
    # The server's own events can't be faked by a page, and bad ones are skipped.
    want = {k: v for k, v in WALK.items() if k != "name"}
    assert seen.events == [("walk", VISIT, want)] * 2


@pytest.mark.parametrize(
    "body",
    [
        "",
        "[]",
        "nope",
        json.dumps({"visit": "me", "events": [WALK]}),
        json.dumps({"visit": 7, "events": [WALK]}),
        json.dumps({"visit": VISIT, "events": []}),
        json.dumps({"visit": VISIT, "events": [WALK] * 21}),
        json.dumps({"visit": VISIT, "events": [WALK, "x" * 9000]}),
    ],
)
def test_bad_batches_are_refused(body: str) -> None:
    client, seen = app()
    assert client.post("/api/events", content=body).status_code == 400
    assert seen.events == []

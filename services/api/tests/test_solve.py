from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from stepsolve_api.main import create_app
from stepsolve_api.readiness import Check
from stepsolve_api.solving import Busy, NoAnswer, Outcome

OK: dict[str, Check] = {"postgres": lambda: None}


def app_with(solver: Any) -> TestClient:
    return TestClient(create_app(OK, solver=solver))


def test_parse_errors_come_back_with_their_position() -> None:
    called = []
    client = app_with(lambda latex: called.append(latex))
    resp = client.post("/api/solve", json={"latex": r"\int x^2"})
    assert resp.status_code == 400
    body = resp.json()
    assert body["error"] == "parse" and body["position"] >= 0 and body["message"]
    assert called == []  # never sent to a worker


def test_solved_problem_includes_the_cache_hash() -> None:
    value = {"kind": "derivative", "methods": [{"id": "basic_rules"}], "answer": "2 x"}
    client = app_with(lambda latex: Outcome(True, value, None, 12.5))
    a = client.post("/api/solve", json={"latex": r"\frac{d}{dx} x^2"}).json()
    b = client.post("/api/solve", json={"latex": r"\frac{d}{dt} t^2"}).json()
    assert a["kind"] == "derivative" and a["worker_ms"] == 12.5
    assert a["hash"] == b["hash"]  # same problem, different letters


def test_sandbox_failures_map_to_messages() -> None:
    for error, status in (
        ("timeout", 422),
        ("memory_limit", 422),
        ("crashed: signal SIGSEGV", 500),
    ):
        client = app_with(lambda latex, e=error: Outcome(False, None, e, 10.0))
        resp = client.post("/api/solve", json={"latex": "x+1"})
        assert resp.status_code == status
        assert resp.json()["error"] == error and resp.json()["message"]


def test_backpressure_and_no_answer() -> None:
    def busy(latex: str) -> Outcome:
        raise Busy

    def silent(latex: str) -> Outcome:
        raise NoAnswer

    resp = app_with(busy).post("/api/solve", json={"latex": "x+1"})
    assert resp.status_code == 503 and resp.headers["retry-after"] == "2"
    assert app_with(silent).post("/api/solve", json={"latex": "x+1"}).status_code == 504


def test_input_length_is_capped() -> None:
    client = app_with(lambda latex: Outcome(True, {}, None, 1.0))
    assert client.post("/api/solve", json={"latex": "x" * 5000}).status_code == 422
    assert client.post("/api/solve", json={"latex": ""}).status_code == 422

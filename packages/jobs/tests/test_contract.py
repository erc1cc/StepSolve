from __future__ import annotations

import json

import pytest

from stepsolve_jobs.contract import AiRequest, Answer, Job, retryable

JOB = Job(id="0" * 64, latex=r"\int x\,dx", problem_hash="h", solver="s")


def test_job_round_trip() -> None:
    assert Job.decode(JOB.encode()) == JOB


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        json.dumps({"v": 1, "id": "0" * 64}),
        json.dumps({"v": 2, "id": "0" * 64, "latex": "x", "problem_hash": "h", "solver": "s"}),
        json.dumps({"v": 1, "id": "../etc", "latex": "x", "problem_hash": "h", "solver": "s"}),
        json.dumps({"v": 1, "id": "0" * 64, "latex": 5, "problem_hash": "h", "solver": "s"}),
    ],
)
def test_malformed_messages_are_rejected(raw: str) -> None:
    with pytest.raises(ValueError, match="malformed"):
        Job.decode(raw)


def test_answer_round_trip() -> None:
    a = Answer(True, {"kind": "equation"}, None, 3.5)
    assert Answer.decode(a.encode()) == a


def test_only_crashes_are_retried() -> None:
    assert retryable("crashed: signal SIGSEGV")
    assert retryable("crashed: exit 9")
    for final in ("timeout", "cpu_limit", "memory_limit", "ZeroDivisionError: x", None, ""):
        assert not retryable(final)


def test_check_jobs_and_ai_requests_round_trip() -> None:
    check = Job("1" * 64, "x^2=4", "h", "s", task="check", proposal={"methods": []}, sources=[])
    assert Job.decode(check.encode()) == check
    asked = Job("1" * 64, "x^2=4", "h", "s", ai=True)
    assert Job.decode(asked.encode()) == asked
    # A phase 5 message (no task, no ai) still reads as a plain solve.
    old = json.dumps({"v": 1, "id": "0" * 64, "latex": "x", "problem_hash": "h", "solver": "s"})
    assert Job.decode(old) == Job("0" * 64, "x", "h", "s")
    req = AiRequest("2" * 64, "x^2=4", "h", "s", "equation", ["Factoring"])
    assert AiRequest.decode(req.encode()) == req


@pytest.mark.parametrize(
    "extra",
    [{"task": "delete"}, {"task": "check"}, {"ai": "yes"}, {"sources": "x"}],
)
def test_malformed_phase_7_fields_are_rejected(extra: dict[str, object]) -> None:
    body = {"v": 1, "id": "0" * 64, "latex": "x", "problem_hash": "h", "solver": "s", **extra}
    with pytest.raises(ValueError, match="malformed"):
        Job.decode(json.dumps(body))
    with pytest.raises(ValueError, match="malformed"):
        AiRequest.decode(json.dumps({"v": 1, "job": "../x", "latex": "x", "kind": "k"}))

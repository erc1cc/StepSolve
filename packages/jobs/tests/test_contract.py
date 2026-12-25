from __future__ import annotations

import json

import pytest

from stepsolve_jobs.contract import Answer, Job, retryable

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

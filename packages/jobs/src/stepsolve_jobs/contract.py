"""The job message, the answer shape, and which failures are worth retrying."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

JOB_ID = re.compile(r"^[0-9a-f]{64}$")
MESSAGE_VERSION = 1


class State(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class Job:
    id: str  # stepsolve_core.jobs.solution_key: the same problem gets the same id
    latex: str
    problem_hash: str  # the canonical hash (variables renamed), kept with the solution
    solver: str  # fingerprint of the API's solver code; workers compare it to their own

    def encode(self) -> str:
        return json.dumps({"v": MESSAGE_VERSION, **asdict(self)})

    @staticmethod
    def decode(raw: str) -> Job:
        """Raises ValueError for anything that isn't a well-formed job message."""
        try:
            body = json.loads(raw)
            job = Job(
                id=body["id"],
                latex=body["latex"],
                problem_hash=body["problem_hash"],
                solver=body["solver"],
            )
        except (TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError(f"malformed job: {exc}") from exc
        if body.get("v") != MESSAGE_VERSION or not JOB_ID.match(str(job.id)):
            raise ValueError("malformed job: bad version or id")
        if not all(isinstance(x, str) for x in (job.latex, job.problem_hash, job.solver)):
            raise ValueError("malformed job: fields must be strings")
        return job


@dataclass(frozen=True)
class Answer:
    """What a finished job produced: a solution, or why there is none."""

    ok: bool
    value: dict[str, Any] | None
    error: str | None
    worker_ms: float

    def encode(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))

    @staticmethod
    def decode(raw: str | bytes) -> Answer:
        body = json.loads(raw)
        return Answer(
            ok=bool(body["ok"]),
            value=body.get("value"),
            error=body.get("error"),
            worker_ms=float(body.get("worker_ms", 0.0)),
        )


def retryable(error: str | None) -> bool:
    """A sandbox crash may be the machine's fault, so it is retried. Running out of time
    or memory, or a solver error, would happen again: those are final answers."""
    return bool(error) and str(error).startswith("crashed")

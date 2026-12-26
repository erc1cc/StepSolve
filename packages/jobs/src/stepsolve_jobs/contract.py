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


TASKS = ("solve", "check")


@dataclass(frozen=True)
class Job:
    """A message on the jobs queue.

    ``task`` is "solve" (SymPy's own methods) or "check" (phase 7: verify the methods a
    model proposed for a job already solved, then add the ones that pass to its stored
    solution). ``ai`` asks for proposals once the solve is done.
    """

    id: str  # stepsolve_core.jobs.solution_key: the same problem gets the same id
    latex: str
    problem_hash: str  # the canonical hash (variables renamed), kept with the solution
    solver: str  # fingerprint of the API's solver code; workers compare it to their own
    task: str = "solve"
    ai: bool = False
    proposal: dict[str, Any] | None = None  # check tasks: the model's methods, unchecked
    sources: list[dict[str, Any]] | None = None  # check tasks: the passages it was shown

    def encode(self) -> str:
        body: dict[str, Any] = {"v": MESSAGE_VERSION, **asdict(self)}
        for optional in ("proposal", "sources"):
            if body[optional] is None:
                del body[optional]
        return json.dumps(body)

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
                task=body.get("task", "solve"),
                ai=body.get("ai", False),
                proposal=body.get("proposal"),
                sources=body.get("sources"),
            )
        except (TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
            raise ValueError(f"malformed job: {exc}") from exc
        if body.get("v") != MESSAGE_VERSION or not JOB_ID.match(str(job.id)):
            raise ValueError("malformed job: bad version or id")
        if not all(isinstance(x, str) for x in (job.latex, job.problem_hash, job.solver)):
            raise ValueError("malformed job: fields must be strings")
        if job.task not in TASKS or not isinstance(job.ai, bool):
            raise ValueError("malformed job: bad task")
        if job.task == "check" and not isinstance(job.proposal, dict):
            raise ValueError("malformed job: a check needs a proposal")
        if job.sources is not None and not isinstance(job.sources, list):
            raise ValueError("malformed job: bad sources")
        return job


@dataclass(frozen=True)
class AiRequest:
    """A message on the AI queue: propose more methods for a solved job (phase 7)."""

    job: str  # the solve job's id; the stored solution the methods will join
    latex: str
    problem_hash: str
    solver: str
    kind: str
    existing: list[str]  # names of the methods already found, so the model avoids them

    def encode(self) -> str:
        return json.dumps({"v": MESSAGE_VERSION, **asdict(self)})

    @staticmethod
    def decode(raw: str) -> AiRequest:
        try:
            body = json.loads(raw)
            req = AiRequest(
                job=body["job"],
                latex=body["latex"],
                problem_hash=body["problem_hash"],
                solver=body["solver"],
                kind=body["kind"],
                existing=[str(n) for n in body.get("existing", [])][:8],
            )
        except (TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError(f"malformed request: {exc}") from exc
        if body.get("v") != MESSAGE_VERSION or not JOB_ID.match(str(req.job)):
            raise ValueError("malformed request: bad version or id")
        if not all(isinstance(x, str) for x in (req.latex, req.kind, req.solver)):
            raise ValueError("malformed request: fields must be strings")
        return req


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

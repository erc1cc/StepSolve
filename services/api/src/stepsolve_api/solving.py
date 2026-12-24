"""POST /api/solve: parse here (fast, and errors point at the exact characters), then
hand the job to a sandboxed worker and wait for its answer.

``Solver`` is the seam: production uses ``RedisSolver``; tests pass a fake.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from stepsolve_core.jobs import MAX_QUEUE, QUEUE, reply_key

SOLVE_TIMEOUT_S = 20  # longer than the sandbox's own wall-clock limit


class Busy(Exception):
    """Too many jobs waiting: tell the client to retry rather than queue forever."""


class NoAnswer(Exception):
    """No worker answered in time."""


@dataclass(frozen=True)
class Outcome:
    ok: bool
    value: dict[str, Any] | None
    error: str | None
    worker_ms: float


class Solver(Protocol):
    def __call__(self, latex: str) -> Outcome: ...


class RedisSolver:
    def __init__(self, client: Any, timeout_s: float = SOLVE_TIMEOUT_S) -> None:
        self.client = client
        self.timeout_s = timeout_s

    def __call__(self, latex: str) -> Outcome:
        if self.client.llen(QUEUE) >= MAX_QUEUE:
            raise Busy
        job_id = uuid.uuid4().hex
        reply = reply_key(job_id)
        self.client.rpush(QUEUE, json.dumps({"id": job_id, "latex": latex, "reply": reply}))
        item = self.client.blpop([reply], timeout=self.timeout_s)
        if item is None:
            raise NoAnswer
        body = json.loads(item[1])
        return Outcome(bool(body["ok"]), body.get("value"), body.get("error"), float(body["ms"]))

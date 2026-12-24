"""The solve-job contract between the API and the workers.

Phase 3 carries it over Redis: the API pushes a job onto ``QUEUE`` and waits on the
job's own reply list; a worker pops the job, solves it in the sandboxed pool and pushes
the result to that reply list. Phase 5 moves the same job onto SQS with its state in
DynamoDB; the job and result shapes stay the same.
"""

from __future__ import annotations

QUEUE = "solve:jobs"
REPLY_PREFIX = "solve:reply:"
REPLY_TTL_S = 60
MAX_QUEUE = 50  # backpressure: the API refuses new jobs past this many waiting
SANDBOX_STATUS_PREFIX = "worker:sandbox:"


def reply_key(job_id: str) -> str:
    return f"{REPLY_PREFIX}{job_id}"

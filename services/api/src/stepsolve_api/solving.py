"""Turning a parsed problem into an answer: cache, then the job queue.

``Jobs`` is the seam: production uses ``JobService`` (Redis and Postgres cache, DynamoDB
job state, SQS queue); tests pass a fake.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from stepsolve_jobs.cache import SolutionCache
from stepsolve_jobs.config import Settings, client
from stepsolve_jobs.contract import Answer, Job, State
from stepsolve_jobs.db import Database
from stepsolve_jobs.queue import JobQueue
from stepsolve_jobs.store import JobStore

log = logging.getLogger("stepsolve.api")

MAX_QUEUE = 50  # backpressure: past this many jobs in the queue, new ones are refused
INLINE_WAIT_S = 2.0  # how long POST /api/solve waits before answering "still working"
POLL_S = 0.02


class Busy(Exception):
    """Too many jobs waiting: tell the client to retry rather than queue forever."""


class Unavailable(Exception):
    """The queue or the job table can't be reached."""


class NotFound(Exception):
    """No such job (never created, or older than a day)."""


@dataclass(frozen=True)
class Progress:
    """Where a job stands. ``answer`` is set once it has finished."""

    job_id: str
    answer: Answer | None
    source: str  # redis | postgres | dynamodb | solved | queued | running | lost


class Jobs(Protocol):
    def submit(self, job: Job, ai: Callable[[], bool] | None = None) -> Progress: ...
    def status(self, job_id: str) -> Progress: ...
    def waiting(self) -> int: ...


class JobService:
    def __init__(
        self,
        cache: SolutionCache,
        store: JobStore,
        queue: JobQueue,
        wait_s: float = INLINE_WAIT_S,
        max_queue: int = MAX_QUEUE,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cache = cache
        self.store = store
        self.queue = queue
        self.wait_s = wait_s
        self.max_queue = max_queue
        self.sleep = sleep

    def submit(self, job: Job, ai: Callable[[], bool] | None = None) -> Progress:
        """``ai`` is asked, only on a cache miss, whether this new job may ask a model
        for more methods (phase 7: it spends the visitor's hourly allowance)."""
        hit = self.cache.get(job.id)
        if hit is not None:
            return Progress(job.id, hit[0], hit[1])
        if self.queue.depth() >= self.max_queue:
            raise Busy
        if ai is not None and ai():
            job = replace(job, ai=True)
        if self.store.create(job):
            try:
                self.queue.send(job.encode())
            except Exception:
                self.store.abandon(job.id)
                raise
        else:
            record = self.store.get(job.id)
            if record is not None and record.answer is not None:
                self.cache.remember(job.id, record.answer)
                return Progress(job.id, record.answer, "dynamodb")
            # Another request created it moments ago: wait for the same answer.
        return self._wait(job.id)

    def _wait(self, job_id: str) -> Progress:
        deadline = time.monotonic() + self.wait_s
        while True:
            answer = self.cache.peek(job_id)
            if answer is not None:
                return Progress(job_id, answer, "solved")
            if time.monotonic() >= deadline:
                return Progress(job_id, None, State.QUEUED)
            self.sleep(POLL_S)

    def status(self, job_id: str) -> Progress:
        answer = self.cache.peek(job_id)
        if answer is not None:
            return Progress(job_id, answer, "redis")
        record = self.store.get(job_id)
        if record is None:
            raise NotFound
        if record.answer is not None:
            self.cache.remember(job_id, record.answer)
            return Progress(job_id, record.answer, "dynamodb")
        if self.store.stale(record):
            return Progress(job_id, None, "lost")
        return Progress(job_id, None, record.state)

    def waiting(self) -> int:
        """Jobs waiting or being solved, roughly."""
        return self.queue.depth()


class LazyJobs:
    """Builds the real JobService on first use, so the API starts (and reports itself
    not ready) even while the queue or table can't be reached yet."""

    def __init__(self, factory: Callable[[], Jobs]) -> None:
        self.factory = factory
        self._jobs: Jobs | None = None
        self._lock = threading.Lock()

    def get(self) -> Jobs:
        # Locked: the first requests after a restart arrive together, and each building
        # its own AWS clients (some 20 MB a set) would double the API's memory.
        with self._lock:
            if self._jobs is None:
                try:
                    self._jobs = self.factory()
                except Exception as exc:
                    log.warning("job service unavailable: %s", exc)
                    raise Unavailable from exc
            return self._jobs

    def submit(self, job: Job, ai: Callable[[], bool] | None = None) -> Progress:
        return self.get().submit(job, ai)

    def status(self, job_id: str) -> Progress:
        return self.get().status(job_id)

    def waiting(self) -> int:
        return self.get().waiting()


def job_service(redis_client: Any, db: Database | None, settings: Settings) -> JobService:
    return JobService(
        SolutionCache(redis_client, db),
        JobStore(client("dynamodb"), settings.table_name, settings.stale_s),
        JobQueue(client("sqs"), settings.queue_name),
    )

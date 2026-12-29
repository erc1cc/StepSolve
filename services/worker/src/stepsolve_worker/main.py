"""Worker entry point: the sandboxed solver pool, fed from the SQS job queue.

One thread on purpose: the pool forks workers, and forking a multi-threaded process is
unsafe. So the heartbeat, the queue intake and the pool all share this one loop.

For each message (see stepsolve_jobs for the whole life of a job):

- malformed: deleted (retrying it can't help);
- already finished (a duplicate delivery): deleted without solving again;
- claimed by a live worker, or already in this worker's hands: put back for later, or
  attached to the job in hand and deleted with it;
- otherwise claimed and solved. A sandbox crash releases the claim and asks SQS for the
  message back at once; SQS counts the deliveries and moves the job to the dead-letter
  queue after ``max_receives``. On the last delivery the job is marked failed first,
  so the student gets an answer instead of waiting for one that will never come.

Phase 7 adds two things. A solve asked to (``job.ai``) is saved with ``more: pending``
and sends a request to the AI queue. A ``check`` job carries the methods a model
proposed for it: the sandbox verifies them (stepsolve_core.solve.proposal), and those
that pass join the stored solution, each citing the textbook passage it follows.
Checks are idempotent (a method already there is not added twice), so they need no
claim in the job table. SymPy's own methods get their textbook citation when saved.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import redis

from stepsolve_core.jobs import PROPOSAL_KINDS, SANDBOX_STATUS_PREFIX, solver_fingerprint
from stepsolve_jobs.cache import MISMATCH_TTL_S, SolutionCache
from stepsolve_jobs.config import Settings, client
from stepsolve_jobs.contract import AiRequest, Answer, Job, retryable
from stepsolve_jobs.db import Database
from stepsolve_jobs.events import save_one
from stepsolve_jobs.queue import JobQueue, Message
from stepsolve_jobs.store import JobStore
from stepsolve_rag.store import Corpus, citation_for
from stepsolve_sandbox import JobResult, Limits, Pool
from stepsolve_worker.heartbeat import HEARTBEAT_INTERVAL_S, HEARTBEAT_TTL_S, beat
from stepsolve_worker.solver import handle, warm

log = logging.getLogger("stepsolve.worker")

# With nothing in hand the worker long-polls SQS: one request per wait, so an idle worker
# makes about 260,000 a month, a quarter of SQS's free million. With jobs in the sandbox it
# only peeks. Heartbeats come between waits, inside their 15 s TTL.
IDLE_WAIT_S = 10
LATER_S = 5  # a duplicate of a job another worker holds comes back after this long
CITATIONS_TTL_S = 600  # how long the method -> textbook passage table is reused
CHECK = "check:"  # in-hand key prefix: a check never collides with a solve of the job


def limits_from_env() -> Limits:
    env = os.environ.get
    return Limits(
        memory_mb=int(env("SANDBOX_MEMORY_MB", "512")),
        address_space_mb=int(env("SANDBOX_ADDRESS_SPACE_MB", "1536")),
        cpu_seconds=int(env("SANDBOX_CPU_SECONDS", "5")),
        wall_seconds=float(env("SANDBOX_WALL_SECONDS", "10")),
        recycle_after=int(env("SANDBOX_RECYCLE_AFTER", "200")),
    )


class NoRedis:
    """For the demo fleet (phase 10, REDIS_URL=none): its machines can't reach the server's
    Redis, and nothing waits there for its answers, which go to DynamoDB."""

    def get(self, name: str) -> None:
        return None

    def set(self, name: str, value: object, ex: int) -> None:
        return None

    def ttl(self, name: str) -> int:
        return -2


@dataclass
class InHand:
    job: Job
    receipts: list[str]  # the delivery being solved, plus duplicates that arrived since
    receives: int
    started: float = field(default_factory=time.monotonic)


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        store: JobStore,
        cache: SolutionCache,
        db: Database | None,
        pool: Pool,
        status: Any,
        worker_id: str,
        settings: Settings,
        ai_queue: JobQueue | None = None,
        citations: Any = None,
        record: Callable[..., None] | None = None,
    ) -> None:
        self.queue = queue
        self.ai_queue = ai_queue  # None: no model-proposed methods
        self.citations = citations  # () -> {method id: citation}, or None
        self.record = record or (lambda name, **data: None)  # usage statistics (phase 9)
        self.store = store
        self.cache = cache
        self.db = db
        self.pool = pool
        self.status = status  # Redis: heartbeat and sandbox status
        self.worker_id = worker_id
        self.settings = settings
        self.solver = solver_fingerprint()
        self.in_hand: dict[str, InHand] = {}
        self.last_beat = 0.0
        self.last_work = time.monotonic()
        self.stopping = False
        self._citations: tuple[float, dict[str, dict[str, str]]] | None = None

    def step(self, idle_wait_s: int = IDLE_WAIT_S) -> None:
        """One turn of the loop: heartbeat, take jobs while the sandbox has room, collect."""
        now = time.time()
        if now - self.last_beat >= HEARTBEAT_INTERVAL_S:
            self.heartbeat(now)
        free = self.pool.idle()
        if free > 0 and not self.stopping:
            wait = 0 if self.in_hand else idle_wait_s
            for message in self.queue.receive(free, wait):
                self.last_work = time.monotonic()
                self.accept(message)
        for result in self.pool.poll(0.02 if self.in_hand else 0):
            self.complete(result)

    def idle_for(self) -> float:
        """Seconds since there was anything to do."""
        return 0.0 if self.in_hand else time.monotonic() - self.last_work

    def accept(self, m: Message) -> None:
        try:
            job = Job.decode(m.body)
        except ValueError as exc:
            log.warning("dropping a malformed message: %s", exc)
            self.queue.delete(m.receipt)
            return
        if job.task == "check":
            self.accept_check(job, m)
            return
        if job.id in self.in_hand:  # a duplicate of the job being solved right here
            self.in_hand[job.id].receipts.append(m.receipt)
            return
        # The claim lapses a little before SQS would hand the message out again, so the
        # next delivery after a worker dies can take it over straight away.
        lease_s = max(1, self.settings.visibility_s - 2)
        if not self.store.claim(job.id, self.worker_id, lease_s):
            record = self.store.get(job.id)
            if record is None or not record.in_flight():
                log.info("job %s already finished; dropping duplicate delivery", job.id[:12])
                self.queue.delete(m.receipt)
            else:  # someone else holds a live claim: look again once it should be done
                self.queue.retry_in(m.receipt, LATER_S)
            return
        self.in_hand[job.id] = InHand(job, [m.receipt], m.receives)
        self.pool.submit(job.id, {"latex": job.latex})

    def accept_check(self, job: Job, m: Message) -> None:
        key = CHECK + job.id
        if key in self.in_hand:
            self.in_hand[key].receipts.append(m.receipt)
            return
        self.in_hand[key] = InHand(job, [m.receipt], m.receives)
        self.pool.submit(key, {"latex": job.latex, "proposal": job.proposal})

    def complete(self, result: JobResult) -> None:
        hand = self.in_hand.pop(result.job_id, None)
        if hand is None:
            return
        if result.job_id.startswith(CHECK):
            self.complete_check(hand, result)
            return
        job = hand.job
        if not result.ok and retryable(result.error):
            if hand.receives < self.settings.max_receives:
                log.warning(
                    "job %s: %s (delivery %d); retrying", job.id[:12], result.error, hand.receives
                )
                self.store.release(job.id, self.worker_id)
            else:
                # The last delivery: answer the student now, and leave the message for SQS
                # to move to the dead-letter queue, where it can be looked at.
                log.error(
                    "job %s: %s on every delivery; to the dead-letter queue",
                    job.id[:12],
                    result.error,
                )
                self.save(job, Answer(False, None, str(result.error), result.ms))
            for receipt in hand.receipts:
                self.queue.retry_in(receipt, 0)
            return
        ask_ai = False
        if result.ok and result.value is not None:
            value = {**result.value, "hash": job.problem_hash}
            self.cite(value)
            ask_ai = self.wants_ai(job, value)
            if ask_ai:
                value["more"], value["more_since"] = "pending", time.time()
            answer = Answer(True, value, None, result.ms)
        else:
            answer = Answer(False, None, result.error or "error", result.ms)
        self.save(job, answer)
        if ask_ai and answer.value is not None:
            self.request_ai(job, answer.value)
        for receipt in hand.receipts:
            self.queue.delete(receipt)
        log.info(
            "job %s %s in %.0f ms", job.id[:12], "ok" if answer.ok else answer.error, result.ms
        )
        found = answer.value or {}
        self.record(
            "job",
            kind=found.get("kind"),
            outcome="failed" if found.get("error") else (answer.error or "ok"),
            count=len(found.get("methods", [])),
            ms=result.ms,
        )

    def wants_ai(self, job: Job, value: dict[str, Any]) -> bool:
        return (
            self.ai_queue is not None
            and job.ai
            and job.solver == self.solver
            and value.get("kind") in PROPOSAL_KINDS
            and not value.get("error")
        )

    def request_ai(self, job: Job, value: dict[str, Any]) -> None:
        assert self.ai_queue is not None
        req = AiRequest(
            job=job.id,
            latex=job.latex,
            problem_hash=job.problem_hash,
            solver=job.solver,
            kind=str(value.get("kind", "")),
            existing=[str(m.get("name", "")) for m in value.get("methods", [])],
        )
        try:
            self.ai_queue.send(req.encode())
        except Exception as exc:  # noqa: BLE001 - the SymPy methods are already saved
            log.warning("job %s: AI request not sent: %s", job.id[:12], exc)
            self.cache.amend(job.id, lambda b: {**b, "more": "done"})

    def complete_check(self, hand: InHand, result: JobResult) -> None:
        job = hand.job
        if not result.ok and retryable(result.error) and hand.receives < self.settings.max_receives:
            for receipt in hand.receipts:
                self.queue.retry_in(receipt, 0)
            return
        checked = result.value if result.ok and isinstance(result.value, dict) else {}
        if not result.ok:
            log.warning("job %s: check failed: %s", job.id[:12], result.error)
        sources = job.sources or []
        added = 0
        kind: str | None = None

        def merge(body: dict[str, Any]) -> dict[str, Any]:
            nonlocal added, kind
            kind = body.get("kind")
            out = {k: v for k, v in body.items() if k != "more_since"}
            methods = list(out.get("methods", []))
            names = {str(m.get("name", "")).strip().lower() for m in methods}
            ids = {m.get("id") for m in methods}
            for m in checked.get("methods", []):
                if m.get("id") in ids or str(m.get("name", "")).strip().lower() in names:
                    continue
                n = m.get("based_on")
                if isinstance(n, int) and 1 <= n <= len(sources):
                    m = {**m, "source": sources[n - 1]}
                methods.append(m)
                added += 1
            seen = {r.get("id") for r in out.get("rejected", [])}
            rejected = list(out.get("rejected", []))
            for r in checked.get("rejected", []):
                if r.get("id") not in seen:
                    rejected.append({**r, "reason": f"suggested by AI; {r.get('reason', '')}"})
            out["methods"], out["rejected"], out["more"] = methods, rejected, "done"
            return out

        self.cache.amend(job.id, merge)
        for receipt in hand.receipts:
            if not result.ok and hand.receives >= self.settings.max_receives:
                continue  # left for SQS to move to the dead-letter queue
            self.queue.delete(receipt)
        log.info("job %s: %d AI methods passed the check in %.0f ms", job.id[:12], added, result.ms)
        if result.ok:
            passed = len(checked.get("methods", []))
            rejected = len(checked.get("rejected", []))
            self.record("ai_check", kind=kind, passed=passed, rejected=rejected)

    def cite(self, value: dict[str, Any]) -> None:
        """Each SymPy method cites the textbook passage that teaches it, if there is one."""
        table = self.citation_table()
        if not table:
            return
        for m in value.get("methods", []):
            source = citation_for(str(m.get("id", "")), table)
            if source is not None:
                m["source"] = source

    def citation_table(self) -> dict[str, dict[str, str]]:
        if self.citations is None:
            return {}
        now = time.monotonic()
        if self._citations is None or now - self._citations[0] > CITATIONS_TTL_S:
            try:
                self._citations = (now, self.citations())
            except Exception as exc:  # noqa: BLE001 - methods without citations are fine
                log.warning("citations unavailable: %s", exc)
                self._citations = (now, {})
        return self._citations[1]

    def save(self, job: Job, answer: Answer) -> None:
        """Durable first: Postgres, then Redis (which the waiting API polls), then the
        job's own state. The message is deleted only after all three."""
        same_solver = job.solver == self.solver
        if not same_solver:
            log.warning("job %s is from solver %s, not %s", job.id[:12], job.solver, self.solver)
        if answer.ok and answer.value is not None and same_solver and self.db is not None:
            try:
                self.db.save_solution(
                    job.id, job.problem_hash, job.solver, job.latex, answer.value, answer.worker_ms
                )
            except Exception as exc:  # noqa: BLE001 - Redis and DynamoDB still get it
                log.warning("postgres write failed: %s", exc)
        self.cache.remember(job.id, answer, None if same_solver else MISMATCH_TTL_S)
        self.store.finish(job.id, self.worker_id, answer)

    def heartbeat(self, now: float) -> None:
        try:
            beat(self.status, self.worker_id, now)
            self.status.set(
                f"{SANDBOX_STATUS_PREFIX}{self.worker_id}",
                json.dumps({**self.pool.status(), "solver": self.solver}),
                ex=HEARTBEAT_TTL_S,
            )
            self.last_beat = now
        except redis.RedisError as exc:
            log.warning("heartbeat failed: %s", exc)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("botocore").setLevel(logging.WARNING)
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    settings = Settings.from_env()
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    status: Any = (
        NoRedis() if redis_url == "none" else redis.Redis.from_url(redis_url, socket_timeout=5)
    )
    # The demo fleet's machines are paid for by the second: they leave when the work is done.
    exit_idle_s = float(os.environ.get("EXIT_WHEN_IDLE_S", "0"))
    url = os.environ.get("DATABASE_URL")
    db = Database(url) if url else None
    pool = Pool(
        handle, size=int(os.environ.get("POOL_SIZE", "2")), limits=limits_from_env(), warm=warm
    )
    t0 = time.perf_counter()
    pool.start()
    log.info(
        "worker %s: %d sandboxed workers ready in %.1f s (%s), solver %s",
        worker_id,
        pool.size,
        time.perf_counter() - t0,
        ", ".join(pool.status()["protections"]),
        solver_fingerprint(),
    )
    queue = connect(lambda: JobQueue(client("sqs"), settings.queue_name))
    ai_queue = None
    if os.environ.get("AI", "on") != "off":
        try:
            ai_queue = connect(lambda: JobQueue(client("sqs"), settings.ai_queue_name))
        except Exception as exc:  # noqa: BLE001 - solving must not wait on the AI queue
            log.warning("no AI queue (%s): solving without model-proposed methods", exc)
    store = JobStore(client("dynamodb"), settings.table_name, settings.stale_s)
    citations = Corpus(db).citations if db is not None else None
    worker = Worker(
        queue,
        store,
        SolutionCache(status, db),
        db,
        pool,
        status,
        worker_id,
        settings,
        ai_queue,
        citations,
        partial(save_one, db) if db is not None else None,
    )

    def stop(*_: object) -> None:
        worker.stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not worker.stopping or worker.in_hand:
        try:
            worker.step()
        except Exception as exc:  # noqa: BLE001 - a dependency blip must not kill the loop
            log.warning("loop error: %s: %s", type(exc).__name__, exc)
            time.sleep(1)
        if exit_idle_s and worker.idle_for() > exit_idle_s:
            log.info("nothing to do for %.0f s: leaving", exit_idle_s)
            worker.stopping = True
    pool.close()
    log.info("worker %s stopped", worker_id)


def connect(make: Any, attempts: int = 30) -> Any:
    """The queue may not exist for a moment at startup (local stand-ins still coming up)."""
    for attempt in range(attempts):
        try:
            return make()
        except Exception as exc:  # noqa: BLE001
            if attempt == attempts - 1:
                raise
            log.info("waiting for the queue: %s", exc)
            time.sleep(1)
    raise AssertionError("unreachable")


if __name__ == "__main__":
    main()

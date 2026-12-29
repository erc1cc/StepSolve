"""The worker loop on a real queue and table (moto, or the local stand-ins under
``make queue-test``) with the real sandboxed pool. These are DESIGN.md's queue fault
tests: a duplicate delivery runs once, a killed worker's job is retried, a poison job
goes to the dead-letter queue."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from stepsolve_core import canonicalize, parse
from stepsolve_core.jobs import solution_key, solver_fingerprint
from stepsolve_jobs.cache import MISMATCH_TTL_S, SolutionCache, cache_key
from stepsolve_jobs.contract import AiRequest, Answer, Job, State
from stepsolve_jobs.store import JobStore
from stepsolve_jobs.testing import LocalAws, local_aws
from stepsolve_sandbox import Limits, Pool
from stepsolve_worker.main import NoRedis, Worker
from stepsolve_worker.solver import handle


class FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str) -> Any:
        return self.kv.get(key)

    def set(self, key: str, value: Any, ex: int) -> None:
        self.kv[key], self.ttls[key] = value, ex

    def ttl(self, key: str) -> int:
        return self.ttls.get(key, -2)


class RecordingDb:
    def __init__(self) -> None:
        self.saved: list[str] = []

    def save_solution(self, key: str, *args: Any) -> None:
        self.saved.append(key)

    def load_solution(self, key: str) -> None:
        return None


def crash(payload: dict[str, Any]) -> dict[str, Any]:
    os._exit(9)  # the sandbox reports "crashed: exit 9"


def hang(payload: dict[str, Any]) -> dict[str, Any]:
    time.sleep(30)
    return {}


def job_for(latex: str, solver: str | None = None, ai: bool = False) -> Job:
    tree = parse(latex)
    return Job(
        id=solution_key(tree),
        latex=latex,
        problem_hash=canonicalize(tree).hash,
        solver=solver or solver_fingerprint(),
        ai=ai,
    )


class Rig:
    """A queue, a table and as many workers as a test wants, all on one LocalAws."""

    def __init__(self, aws: LocalAws) -> None:
        self.aws = aws
        self.queue = aws.queue()
        self.redis = FakeRedis()
        self.db = RecordingDb()
        self.store = JobStore(aws.dynamodb, aws.settings.table_name, aws.settings.stale_s)
        self.pools: list[Pool] = []

    def worker(
        self,
        name: str,
        handler: Callable[[dict[str, Any]], dict[str, Any]] = handle,
        wall_s: float = 20,
        ai: bool = False,
        citations: Any = None,
        record: Any = None,
    ) -> Worker:
        pool = Pool(handler, size=1, limits=Limits(wall_seconds=wall_s))
        pool.start()
        self.pools.append(pool)
        cache = SolutionCache(self.redis, self.db)  # type: ignore[arg-type]
        return Worker(
            self.queue,
            self.store,
            cache,
            self.db,  # type: ignore[arg-type]
            pool,
            self.redis,
            name,
            self.aws.settings,
            self.aws.ai_queue() if ai else None,
            citations,
            record,
        )

    def submit(self, job: Job) -> None:
        assert self.store.create(job)
        self.queue.send(job.encode())

    def run_until(self, done: Callable[[], bool], *workers: Worker, timeout_s: float = 30) -> None:
        deadline = time.monotonic() + timeout_s
        while not done():
            assert time.monotonic() < deadline, "timed out"
            for w in workers:
                w.step(idle_wait_s=1)

    def state(self, job: Job) -> State | None:
        record = self.store.get(job.id)
        return record.state if record else None

    def close(self) -> None:
        for p in self.pools:
            p.close()


@pytest.fixture
def rig() -> Iterator[Rig]:
    with local_aws(visibility_s=2, max_receives=3) as aws:
        r = Rig(aws)
        try:
            yield r
        finally:
            r.close()


def finished(rig: Rig, job: Job) -> Callable[[], bool]:
    return lambda: rig.state(job) in (State.DONE, State.FAILED)


def test_handler_solves_and_reports_parse_errors() -> None:
    out = handle({"latex": r"\int x e^x\,dx"})
    assert out["kind"] == "indefinite_integral" and out["methods"]
    bad = handle({"latex": r"\int x^2"})
    assert bad["methods"] == [] and bad["error"]
    assert handle({})["error"]


def test_a_job_is_solved_saved_and_deleted(rig: Rig) -> None:
    job = job_for(r"x^2-5x+6=0")
    rig.submit(job)
    w = rig.worker("w1")
    rig.run_until(finished(rig, job), w)
    record = rig.store.get(job.id)
    assert record is not None and record.state == State.DONE and record.attempts == 1
    assert record.answer is not None and record.answer.ok
    assert record.answer.value is not None and record.answer.value["kind"] == "equation"
    assert record.answer.value["hash"] == job.problem_hash
    cached = Answer.decode(rig.redis.kv[cache_key(job.id)])
    assert cached == record.answer
    assert rig.db.saved == [job.id]
    assert rig.aws.drain(rig.queue) == []  # the message is gone
    assert "worker:heartbeat:w1" in rig.redis.kv and "worker:sandbox:w1" in rig.redis.kv


def test_a_demo_fleet_worker_needs_no_redis_or_postgres_and_knows_when_it_is_idle(
    rig: Rig,
) -> None:
    job = job_for(r"x^2-5x+6=0")
    rig.submit(job)
    rig.redis = NoRedis()  # type: ignore[assignment]
    rig.db = None  # type: ignore[assignment]
    w = rig.worker("fleet")
    w.last_work -= 100
    assert w.idle_for() > 99
    rig.run_until(finished(rig, job), w)
    assert rig.state(job) == State.DONE and w.idle_for() < 30
    assert rig.aws.drain(rig.queue) == []


def test_a_duplicate_delivery_runs_once(rig: Rig) -> None:
    job = job_for(r"\frac{d}{dx} \sin x")
    rig.submit(job)
    rig.queue.send(job.encode())  # SQS delivers at least once: here, twice
    w = rig.worker("w1")
    rig.run_until(lambda: rig.state(job) == State.DONE and not rig.aws.drain(rig.queue, 0), w)
    record = rig.store.get(job.id)
    assert record is not None and record.attempts == 1
    assert w.pool.stats.jobs == 1  # solved once
    for _ in range(3):  # the duplicate, if it was still out, comes back and is dropped
        w.step(idle_wait_s=1)
    assert w.pool.stats.jobs == 1
    assert rig.aws.drain(rig.queue, 1) == []


def test_a_killed_workers_job_is_retried(rig: Rig) -> None:
    job = job_for(r"\int x \cos x\,dx")
    rig.submit(job)
    dying = rig.worker("dying", hang)
    rig.run_until(lambda: rig.state(job) == State.RUNNING, dying)
    # The worker dies with the job in hand: no answer, no delete, its claim just lapses.
    dying.pool.close()
    survivor = rig.worker("survivor")
    rig.run_until(finished(rig, job), survivor)
    record = rig.store.get(job.id)
    assert record is not None and record.state == State.DONE and record.attempts == 2
    assert record.owner is None
    assert rig.aws.drain(rig.queue) == []


def test_a_poison_job_goes_to_the_dead_letter_queue(rig: Rig) -> None:
    job = job_for("x+2=5")
    rig.submit(job)
    w = rig.worker("w1", crash)
    rig.run_until(lambda: rig.state(job) == State.FAILED, w)
    record = rig.store.get(job.id)
    assert record is not None and record.attempts == 3
    assert record.answer is not None and record.answer.error == "crashed: exit 9"
    # The student already has an answer; the message itself moves to the DLQ on the next
    # receive after its last delivery.
    deadline = time.monotonic() + 20
    dead: list[str] = []
    while not dead:
        assert time.monotonic() < deadline, "never reached the dead-letter queue"
        w.step(idle_wait_s=1)
        dead = rig.aws.drain(rig.aws.dlq(), 0)
    assert [Job.decode(b).id for b in dead] == [job.id]
    assert rig.aws.drain(rig.queue, 1) == []
    assert w.pool.stats.crashes == 3


def test_running_out_of_time_is_final_not_retried(rig: Rig) -> None:
    job = job_for("x+3=5")
    rig.submit(job)
    w = rig.worker("w1", hang, wall_s=1)
    rig.run_until(finished(rig, job), w)
    record = rig.store.get(job.id)
    assert record is not None and record.state == State.FAILED and record.attempts == 1
    assert record.answer is not None and record.answer.error == "timeout"
    assert rig.db.saved == []  # only solutions go to Postgres
    assert rig.aws.drain(rig.queue, 1) == []


def test_malformed_messages_are_dropped(rig: Rig) -> None:
    rig.queue.send("not a job")
    w = rig.worker("w1")
    for _ in range(3):
        w.step(idle_wait_s=1)
    assert w.pool.stats.jobs == 0
    assert rig.aws.drain(rig.queue, 1) == []


def test_an_answer_from_another_solver_version_is_kept_only_briefly(rig: Rig) -> None:
    job = job_for("x+4=5", solver="0" * 16)  # sent by an API on a different commit
    rig.submit(job)
    w = rig.worker("w1")
    rig.run_until(finished(rig, job), w)
    assert rig.redis.ttls[cache_key(job.id)] == MISMATCH_TTL_S
    assert rig.db.saved == []


# -- phase 7: AI requests, check jobs, citations ----------------------------------------

BY_PARTS = {
    "book": "OpenStax Calculus Volume 2",
    "section": "3.1 Integration by Parts",
    "title": "Integration by Parts",
    "url": "https://openstax.org/x",
    "license": "L",
}


def ai_method(name: str, latex: str, based_on: int) -> dict[str, Any]:
    step = {"rule": "Step", "why": "", "latex": latex, "relation": "equal"}
    return {"name": name, "when": "Sometimes.", "based_on": based_on, "steps": [step]}


def stored(rig: Rig, job: Job) -> dict[str, Any]:
    answer = Answer.decode(rig.redis.kv[cache_key(job.id)])
    assert answer.value is not None
    return answer.value


def test_a_solve_that_asks_for_ai_is_pending_and_sends_a_request(rig: Rig) -> None:
    job = job_for(r"\int x e^x\,dx", ai=True)
    rig.submit(job)
    w = rig.worker("w1", ai=True, citations=lambda: {"by_parts": BY_PARTS})
    rig.run_until(finished(rig, job), w)
    value = stored(rig, job)
    assert value["more"] == "pending" and value["more_since"] > 0
    by_parts = next(m for m in value["methods"] if m["id"] == "by_parts")
    assert by_parts["source"] == BY_PARTS
    (body,) = rig.aws.drain(rig.aws.ai_queue())
    req = AiRequest.decode(body)
    assert req.job == job.id and req.kind == "indefinite_integral"
    assert "Integration by parts" in req.existing


@pytest.mark.parametrize(
    ("latex", "ai"),
    [(r"\int x e^x\,dx", False), (r"\det\begin{pmatrix}1&2\\3&4\end{pmatrix}", True)],
)
def test_no_request_without_the_flag_or_for_other_kinds(rig: Rig, latex: str, ai: bool) -> None:
    job = job_for(latex, ai=ai)
    rig.submit(job)
    w = rig.worker("w1", ai=True)
    rig.run_until(finished(rig, job), w)
    assert "more" not in stored(rig, job)
    assert rig.aws.drain(rig.aws.ai_queue()) == []


def test_a_check_adds_the_methods_that_pass_once(rig: Rig) -> None:
    job = job_for(r"\int x e^x\,dx", ai=True)
    rig.submit(job)
    noted: list[tuple[str, dict[str, Any]]] = []
    w = rig.worker("w1", ai=True, record=lambda name, **data: noted.append((name, data)))
    rig.run_until(finished(rig, job), w)
    before = len(stored(rig, job)["methods"])
    good = ai_method("Tabular integration", "x e^x - e^x", 1)
    bad = ai_method("Wrong", "x e^x", 0)
    check = Job(
        job.id,
        job.latex,
        job.problem_hash,
        job.solver,
        task="check",
        proposal={"methods": [good, bad]},
        sources=[BY_PARTS],
    )
    rig.queue.send(check.encode())
    rig.queue.send(check.encode())  # delivered twice
    rig.run_until(lambda: stored(rig, job).get("more") == "done", w)
    for _ in range(3):
        w.step(idle_wait_s=1)
    value = stored(rig, job)
    ai = [m for m in value["methods"] if m.get("origin") == "ai"]
    assert len(value["methods"]) == before + 1 and len(ai) == 1
    assert ai[0]["name"] == "Tabular integration" and ai[0]["source"] == BY_PARTS
    assert "more_since" not in value
    assert any(r["reason"].startswith("suggested by AI") for r in value["rejected"])
    assert rig.aws.drain(rig.queue, 1) == []
    # What the usage statistics get: how it went, not the problem.
    (name, solve), (check_name, checked) = noted[:2]
    assert name == "job" and solve.pop("ms") > 0
    assert solve == {"kind": "indefinite_integral", "outcome": "ok", "count": before}
    assert check_name == "ai_check"
    assert checked == {"kind": "indefinite_integral", "passed": 1, "rejected": 1}

"""POST /api/solve and GET /api/jobs/{id} with a fake job service."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi.testclient import TestClient

from stepsolve_api.limits import RateLimiter
from stepsolve_api.main import Limits, create_app
from stepsolve_api.readiness import Check
from stepsolve_api.solving import Busy, LazyJobs, NotFound, Progress, Unavailable
from stepsolve_jobs.contract import Answer, Job

OK: dict[str, Check] = {"postgres": lambda: None}
SOLVED = {"kind": "derivative", "methods": [{"id": "basic_rules"}], "answer": "2 x", "hash": "h"}


class FakeJobs:
    """Answers every job with ``result`` (an Answer, an exception, or None: pending)."""

    def __init__(self, result: Any = None, source: str = "solved") -> None:
        self.result = result
        self.source = source
        self.submitted: list[Job] = []
        self.ai_asked: list[bool | None] = []
        self.statuses: dict[str, Any] = {}

    def submit(self, job: Job, ai: Any = None) -> Progress:
        self.submitted.append(job)
        self.ai_asked.append(ai() if ai is not None else None)
        if isinstance(self.result, Exception):
            raise self.result
        return Progress(job.id, self.result, self.source if self.result else "queued")

    def status(self, job_id: str) -> Progress:
        found = self.statuses.get(job_id)
        if found is None:
            raise NotFound
        if isinstance(found, Exception):
            raise found
        return found  # type: ignore[no-any-return]

    def waiting(self) -> int:
        return 3


def app_with(jobs: FakeJobs, **kw: Any) -> TestClient:
    return TestClient(create_app(OK, jobs=jobs, **kw))


def test_parse_errors_come_back_with_their_position() -> None:
    jobs = FakeJobs()
    resp = app_with(jobs).post("/api/solve", json={"latex": r"\int x^2"})
    assert resp.status_code == 400
    body = resp.json()
    assert body["error"] == "parse" and body["position"] >= 0 and body["message"]
    assert jobs.submitted == []  # never sent to a worker


def test_a_solved_problem_says_where_it_came_from() -> None:
    jobs = FakeJobs(Answer(True, SOLVED, None, 12.5), source="redis")
    body = app_with(jobs).post("/api/solve", json={"latex": r"\frac{d}{dx} x^2"}).json()
    assert body["kind"] == "derivative" and body["worker_ms"] == 12.5
    assert body["cache"] == "redis" and body["job"] == jobs.submitted[0].id


def test_jobs_are_keyed_by_the_problem_as_written() -> None:
    jobs = FakeJobs(Answer(True, SOLVED, None, 1.0))
    client = app_with(jobs)
    for latex in ("x^2+1", "1+x^2", "t^2+1"):
        client.post("/api/solve", json={"latex": latex})
    a, b, c = jobs.submitted
    assert a.id == b.id  # same problem, reordered
    assert a.id != c.id  # different letter: its steps would read differently
    assert a.problem_hash == c.problem_hash  # ...though it is the same problem
    assert a.latex == "x^2+1" and len(a.solver) == 16


def test_a_slow_job_answers_202_with_where_to_poll() -> None:
    jobs = FakeJobs(None)
    resp = app_with(jobs).post("/api/solve", json={"latex": "x+1"})
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued" and body["poll"] == f"/api/jobs/{body['job']}"


def test_sandbox_failures_map_to_messages() -> None:
    for error, status in (
        ("timeout", 422),
        ("memory_limit", 422),
        ("crashed: signal SIGSEGV", 500),
    ):
        jobs = FakeJobs(Answer(False, None, error, 10.0))
        resp = app_with(jobs).post("/api/solve", json={"latex": "x+1"})
        assert resp.status_code == status
        assert resp.json()["error"] == error and resp.json()["message"]


def test_busy_and_unavailable_say_when_to_retry() -> None:
    busy = app_with(FakeJobs(Busy())).post("/api/solve", json={"latex": "x+1"})
    assert busy.status_code == 503 and busy.headers["retry-after"] == "2"
    assert busy.json()["error"] == "busy"
    down = app_with(FakeJobs(Unavailable())).post("/api/solve", json={"latex": "x+1"})
    assert down.status_code == 503 and down.json()["error"] == "unavailable"


def test_polling_a_job() -> None:
    jobs = FakeJobs()
    done, running, lost = "a" * 64, "b" * 64, "c" * 64
    jobs.statuses = {
        done: Progress(done, Answer(True, SOLVED, None, 3.0), "dynamodb"),
        running: Progress(running, None, "running"),
        lost: Progress(lost, None, "lost"),
    }
    client = app_with(jobs)
    ok = client.get(f"/api/jobs/{done}")
    assert ok.status_code == 200 and ok.json()["answer"] == "2 x"
    assert client.get(f"/api/jobs/{running}").status_code == 202
    assert client.get(f"/api/jobs/{lost}").status_code == 504
    assert client.get(f"/api/jobs/{'d' * 64}").status_code == 404
    assert client.get("/api/jobs/not-a-job-id").status_code == 404


def test_input_length_is_capped() -> None:
    client = app_with(FakeJobs(Answer(True, {}, None, 1.0)))
    assert client.post("/api/solve", json={"latex": "x" * 5000}).status_code == 422
    assert client.post("/api/solve", json={"latex": ""}).status_code == 422


class CountingRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.ops: list[tuple[str, str]] = []

    def pipeline(self) -> CountingRedis:
        self.ops = []
        return self

    def incr(self, key: str) -> None:
        self.ops.append(("incr", key))

    def expire(self, key: str, ttl: int) -> None:
        pass

    def execute(self) -> list[int]:
        key = self.ops[0][1]
        self.counts[key] = self.counts.get(key, 0) + 1
        return [self.counts[key], 1]


def test_solving_is_rate_limited_per_ip() -> None:
    jobs = FakeJobs(Answer(True, SOLVED, None, 1.0))
    limiter = RateLimiter(CountingRedis(), clock=lambda: 120.0)
    client = app_with(jobs, limiter=limiter, limits=Limits(solve=3, poll=100))
    codes = [client.post("/api/solve", json={"latex": "x+1"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    blocked = client.post("/api/solve", json={"latex": "x+1"})
    assert blocked.json()["error"] == "rate_limited" and int(blocked.headers["retry-after"]) > 0
    assert len(jobs.submitted) == 3


def test_ai_is_offered_for_proposal_kinds_within_the_hourly_allowance() -> None:
    jobs = FakeJobs(Answer(True, SOLVED, None, 1.0))
    limiter = RateLimiter(CountingRedis(), clock=lambda: 120.0)
    client = app_with(jobs, limiter=limiter, limits=Limits(solve=30, poll=100, ai=2))
    for latex in (r"\int x\,dx", r"\int x^2\,dx", r"\int x^3\,dx"):
        client.post("/api/solve", json={"latex": latex})
    assert jobs.ai_asked == [True, True, False]
    client.post("/api/solve", json={"latex": r"\det\begin{pmatrix}1&2\\3&4\end{pmatrix}"})
    assert jobs.ai_asked[-1] is None  # determinants take no proposals


def test_ai_can_be_switched_off(monkeypatch: Any) -> None:
    monkeypatch.setenv("AI", "off")
    jobs = FakeJobs(Answer(True, SOLVED, None, 1.0))
    app_with(jobs).post("/api/solve", json={"latex": r"\int x\,dx"})
    assert jobs.ai_asked == [None]


def test_a_solution_waiting_too_long_for_ai_methods_says_done() -> None:
    import time  # noqa: PLC0415

    fresh = {**SOLVED, "more": "pending", "more_since": time.time()}
    stale = {**SOLVED, "more": "pending", "more_since": time.time() - 600}
    for value, expected in ((fresh, "pending"), (stale, "done")):
        jobs = FakeJobs(Answer(True, value, None, 1.0))
        body = app_with(jobs).post("/api/solve", json={"latex": r"\frac{d}{dx} x^2"}).json()
        assert body["more"] == expected and "more_since" not in body


def test_first_requests_together_build_one_job_service() -> None:
    built: list[FakeJobs] = []

    def build() -> FakeJobs:
        time.sleep(0.05)
        built.append(FakeJobs())
        return built[-1]

    lazy = LazyJobs(build)
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda _: lazy.get(), range(6)))
    assert len(built) == 1 and all(j is built[0] for j in got)

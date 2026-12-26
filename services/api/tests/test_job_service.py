"""The API side of a job on a real queue and table (moto, or the local stand-ins)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import Request

from stepsolve_api.limits import RateLimiter, client_ip
from stepsolve_api.solving import Busy, JobService, NotFound
from stepsolve_jobs.cache import SolutionCache, cache_key
from stepsolve_jobs.contract import Answer, Job, State
from stepsolve_jobs.store import JobStore
from stepsolve_jobs.testing import LocalAws, local_aws

JOB = Job(id="e" * 64, latex="x+1", problem_hash="h" * 64, solver="s" * 16)
SOLVED = Answer(True, {"kind": "expression", "methods": []}, None, 2.0)


class FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, Any] = {}

    def get(self, key: str) -> Any:
        return self.kv.get(key)

    def set(self, key: str, value: Any, ex: int) -> None:
        self.kv[key] = value


class Rig:
    def __init__(self, aws: LocalAws) -> None:
        self.aws = aws
        self.redis = FakeRedis()
        self.queue = aws.queue()
        self.store = JobStore(aws.dynamodb, aws.settings.table_name, aws.settings.stale_s)
        self.service = JobService(
            SolutionCache(self.redis, None), self.store, self.queue, wait_s=0.05
        )


@pytest.fixture
def rig() -> Iterator[Rig]:
    with local_aws() as aws:
        yield Rig(aws)


def test_a_miss_creates_one_job_and_sends_one_message(rig: Rig) -> None:
    first = rig.service.submit(JOB)
    second = rig.service.submit(JOB)  # a retry, or another student with the same problem
    assert first.answer is None and second.answer is None
    assert [Job.decode(b) for b in rig.aws.drain(rig.queue)] == [JOB]
    record = rig.store.get(JOB.id)
    assert record is not None and record.state == State.QUEUED


def test_a_cached_answer_never_touches_the_queue(rig: Rig) -> None:
    rig.redis.set(cache_key(JOB.id), SOLVED.encode(), ex=60)
    p = rig.service.submit(JOB)
    assert p.answer == SOLVED and p.source == "redis"
    assert rig.store.get(JOB.id) is None
    assert rig.aws.drain(rig.queue, 0) == []


def test_the_wait_returns_as_soon_as_a_worker_answers(rig: Rig) -> None:
    answered = {"n": 0}

    def sleep(_: float) -> None:  # stands in for a worker finishing during the wait
        answered["n"] += 1
        rig.redis.set(cache_key(JOB.id), SOLVED.encode(), ex=60)

    rig.service.sleep = sleep
    rig.service.wait_s = 5
    p = rig.service.submit(JOB)
    assert p.answer == SOLVED and p.source == "solved" and answered["n"] == 1


def test_a_finished_job_is_answered_from_its_record(rig: Rig) -> None:
    rig.store.create(JOB)
    rig.store.claim(JOB.id, "w1", 30)
    rig.store.finish(JOB.id, "w1", SOLVED)
    p = rig.service.submit(JOB)  # Redis lost it (restart): DynamoDB still has it
    assert p.answer == SOLVED and p.source == "dynamodb"
    assert rig.redis.get(cache_key(JOB.id)) is not None  # and Redis has it again


def test_status_walks_through_a_jobs_life(rig: Rig) -> None:
    with pytest.raises(NotFound):
        rig.service.status(JOB.id)
    rig.service.submit(JOB)
    assert rig.service.status(JOB.id).source == State.QUEUED
    rig.store.claim(JOB.id, "w1", 30)
    assert rig.service.status(JOB.id).source == State.RUNNING
    rig.store.finish(JOB.id, "w1", SOLVED)
    assert rig.service.status(JOB.id).answer == SOLVED


def test_backpressure_refuses_new_jobs_when_the_queue_is_full(rig: Rig) -> None:
    rig.service.max_queue = 2
    for i in range(2):
        rig.service.submit(Job(id=f"{i}" * 64, latex="x", problem_hash="h", solver="s"))
    rig.queue._depth = None  # don't wait out the depth cache
    with pytest.raises(Busy):
        rig.service.submit(JOB)
    assert rig.store.get(JOB.id) is None


def test_a_send_that_fails_leaves_nothing_behind(rig: Rig) -> None:
    def broken(body: str) -> None:
        raise ConnectionError("SQS is down")

    rig.queue.send = broken  # type: ignore[method-assign]
    with pytest.raises(ConnectionError):
        rig.service.submit(JOB)
    assert rig.store.get(JOB.id) is None  # the next request starts cleanly


def request_from(host: str, forwarded: str | None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "headers": headers, "client": (host, 1234)})


def test_client_ip_trusts_only_cloudfronts_entry() -> None:
    spoofed = request_from("130.176.0.1", "6.6.6.6, 203.0.113.9")
    assert client_ip(spoofed, behind_cloudfront=True) == "203.0.113.9"
    assert client_ip(spoofed, behind_cloudfront=False) == "130.176.0.1"
    assert client_ip(request_from("127.0.0.1", None), behind_cloudfront=True) == "127.0.0.1"


def test_rate_limit_windows_reset() -> None:
    class Counter:
        def __init__(self) -> None:
            self.n: dict[str, int] = {}
            self.key = ""

        def pipeline(self) -> Counter:
            return self

        def incr(self, key: str) -> None:
            self.key = key

        def expire(self, key: str, ttl: int) -> None:
            pass

        def execute(self) -> list[int]:
            self.n[self.key] = self.n.get(self.key, 0) + 1
            return [self.n[self.key], 1]

    now = {"t": 30.0}
    limiter = RateLimiter(Counter(), clock=lambda: now["t"])
    assert [limiter.check("solve", "ip", 2).allowed for _ in range(3)] == [True, True, False]
    assert limiter.check("solve", "ip", 2).retry_after_s == 30
    assert limiter.check("solve", "other-ip", 2).allowed
    now["t"] = 61.0
    assert limiter.check("solve", "ip", 2).allowed


def test_the_ai_allowance_is_asked_only_on_a_miss(rig: Rig) -> None:
    asked: list[bool] = []

    def ai() -> bool:
        asked.append(True)
        return True

    rig.service.submit(JOB, ai)
    (body,) = rig.aws.drain(rig.queue)
    assert Job.decode(body).ai is True and len(asked) == 1
    rig.redis.set(cache_key(JOB.id), SOLVED.encode(), ex=60)
    rig.service.submit(JOB, ai)  # cached: no allowance spent, no job
    assert len(asked) == 1


def test_hour_long_windows() -> None:
    class Counter:
        def __init__(self) -> None:
            self.n: dict[str, int] = {}
            self.key = ""
            self.ttl = 0

        def pipeline(self) -> Counter:
            return self

        def incr(self, key: str) -> None:
            self.key = key

        def expire(self, key: str, ttl: int) -> None:
            self.ttl = ttl

        def execute(self) -> list[int]:
            self.n[self.key] = self.n.get(self.key, 0) + 1
            return [self.n[self.key], 1]

    now = {"t": 100.0}
    counter = Counter()
    limiter = RateLimiter(counter, clock=lambda: now["t"])
    assert [limiter.check("ai", "ip", 1, window_s=3600).allowed for _ in range(2)] == [True, False]
    assert counter.ttl == 3605
    assert limiter.check("ai", "ip", 1, window_s=3600).retry_after_s == 3500
    now["t"] = 3700.0
    assert limiter.check("ai", "ip", 1, window_s=3600).allowed

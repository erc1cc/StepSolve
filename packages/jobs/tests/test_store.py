"""Job state in DynamoDB: every transition is a conditional write."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from stepsolve_jobs.contract import Answer, Job, State
from stepsolve_jobs.store import JobStore
from stepsolve_jobs.testing import LocalAws, local_aws

JOB = Job(id="a" * 64, latex="x+1", problem_hash="h" * 64, solver="s" * 16)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def aws() -> Iterator[LocalAws]:
    with local_aws() as a:
        yield a


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(aws: LocalAws, clock: Clock) -> JobStore:
    return JobStore(aws.dynamodb, aws.settings.table_name, stale_s=120, clock=clock)


def test_only_the_first_create_wins(store: JobStore) -> None:
    assert store.create(JOB)
    assert not store.create(JOB)
    record = store.get(JOB.id)
    assert record is not None and record.state == State.QUEUED and record.attempts == 0


def test_a_lost_job_is_started_over(store: JobStore, clock: Clock) -> None:
    assert store.create(JOB)
    clock.now += 60
    assert not store.create(JOB)  # still fresh: join it
    clock.now += 61
    record = store.get(JOB.id)
    assert record is not None and store.stale(record)
    assert store.create(JOB)  # nobody answered in two minutes: start again


def test_claims_exclude_each_other_until_the_lease_lapses(store: JobStore, clock: Clock) -> None:
    store.create(JOB)
    assert store.claim(JOB.id, "w1", lease_s=30)
    assert not store.claim(JOB.id, "w2", lease_s=30)
    clock.now += 31  # w1 died without finishing
    assert store.claim(JOB.id, "w2", lease_s=30)
    record = store.get(JOB.id)
    assert record is not None
    assert record.state == State.RUNNING and record.owner == "w2" and record.attempts == 2


def test_only_the_claim_holder_can_finish(store: JobStore) -> None:
    store.create(JOB)
    store.claim(JOB.id, "w1", lease_s=30)
    answer = Answer(True, {"kind": "derivative", "methods": []}, None, 12.5)
    assert not store.finish(JOB.id, "w2", answer)
    assert store.finish(JOB.id, "w1", answer)
    record = store.get(JOB.id)
    assert record is not None and record.state == State.DONE and record.answer == answer
    assert not store.claim(JOB.id, "w3", lease_s=30)  # finished jobs can't be claimed
    assert not store.create(JOB)  # nor recreated


def test_failures_keep_their_reason(store: JobStore) -> None:
    store.create(JOB)
    store.claim(JOB.id, "w1", lease_s=30)
    store.finish(JOB.id, "w1", Answer(False, None, "timeout", 10_000.0))
    record = store.get(JOB.id)
    assert record is not None and record.state == State.FAILED
    assert record.answer is not None and record.answer.error == "timeout"


def test_release_hands_the_job_back(store: JobStore) -> None:
    store.create(JOB)
    store.claim(JOB.id, "w1", lease_s=30)
    store.release(JOB.id, "w1")
    assert store.claim(JOB.id, "w2", lease_s=30)


def test_abandon_removes_only_an_untouched_job(store: JobStore) -> None:
    store.create(JOB)
    store.abandon(JOB.id)
    assert store.get(JOB.id) is None
    store.create(JOB)
    store.claim(JOB.id, "w1", lease_s=30)
    store.abandon(JOB.id)  # a worker has it: keep it
    assert store.get(JOB.id) is not None


def test_a_missing_job_is_none(store: JobStore) -> None:
    assert store.get("b" * 64) is None
    assert not store.claim("b" * 64, "w1", lease_s=30)

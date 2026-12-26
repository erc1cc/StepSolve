"""Test support: a fresh queue, dead-letter queue and jobs table for each test.

By default they live in moto (AWS faked in memory, no Docker). With ``JOBS_TEST_SQS``
and ``JOBS_TEST_DYNAMODB`` set to the stand-ins' addresses (``make queue-test`` sets
them), they are created on the running local stand-ins instead (ElasticMQ and DynamoDB
Local), whose timing and redelivery behaviour is closer to the real services. Only
tests import this; moto is a dev dependency.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from typing import Any

from stepsolve_jobs.config import Settings, client
from stepsolve_jobs.local import ensure_queues, ensure_table
from stepsolve_jobs.queue import JobQueue

ENDPOINT_VARS = ("AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_SQS", "AWS_ENDPOINT_URL_DYNAMODB")
FAKE_CREDENTIALS = {
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",  # noqa: S105 - moto's placeholder, not a secret
    "AWS_DEFAULT_REGION": "us-east-2",
    "AWS_REGION": "us-east-2",
}


@dataclass(frozen=True)
class LocalAws:
    settings: Settings
    sqs: Any
    dynamodb: Any
    real_standins: bool

    def queue(self) -> JobQueue:
        return JobQueue(self.sqs, self.settings.queue_name)

    def ai_queue(self) -> JobQueue:
        return JobQueue(self.sqs, self.settings.ai_queue_name)

    def dlq(self) -> JobQueue:
        return JobQueue(self.sqs, self.settings.dlq_name)

    def drain(self, q: JobQueue, wait_s: int = 1) -> list[str]:
        """Every message bodies currently visible on ``q`` (and deletes them)."""
        bodies: list[str] = []
        while batch := q.receive(10, wait_s):
            for m in batch:
                bodies.append(m.body)
                q.delete(m.receipt)
        return bodies


@contextmanager
def local_aws(
    visibility_s: int = 2, max_receives: int = 3, stale_s: int = 120
) -> Iterator[LocalAws]:
    endpoint = os.environ.get("JOBS_TEST_SQS")
    suffix = uuid.uuid4().hex[:10]
    settings = replace(
        Settings(),
        queue_name=f"test-jobs-{suffix}",
        ai_queue_name=f"test-ai-{suffix}",
        table_name=f"test-jobs-{suffix}",
        visibility_s=visibility_s,
        max_receives=max_receives,
        stale_s=stale_s,
    )
    saved = {k: os.environ.get(k) for k in [*FAKE_CREDENTIALS, *ENDPOINT_VARS]}
    os.environ.update(FAKE_CREDENTIALS)
    with ExitStack() as stack:
        for var in ENDPOINT_VARS:
            os.environ.pop(var, None)
        if endpoint:
            os.environ["AWS_ENDPOINT_URL_SQS"] = endpoint
            os.environ["AWS_ENDPOINT_URL_DYNAMODB"] = os.environ["JOBS_TEST_DYNAMODB"]
        else:
            from moto import mock_aws  # noqa: PLC0415 - dev dependency, tests only

            stack.enter_context(mock_aws())
        try:
            sqs, dynamodb = client("sqs"), client("dynamodb")
            ensure_queues(sqs, settings)
            ensure_table(dynamodb, settings)
            yield LocalAws(settings, sqs, dynamodb, bool(endpoint))
            if endpoint:  # moto forgets everything on exit; the stand-ins don't
                for name in (settings.queue_name, settings.ai_queue_name, settings.dlq_name):
                    sqs.delete_queue(QueueUrl=sqs.get_queue_url(QueueName=name)["QueueUrl"])
                dynamodb.delete_table(TableName=settings.table_name)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

"""Settings from the environment, and the AWS clients built from them.

Locally, ``AWS_ENDPOINT_URL_SQS`` and ``AWS_ENDPOINT_URL_DYNAMODB`` point boto3 at the
stand-ins in compose.yaml (ElasticMQ, DynamoDB Local); botocore reads them on its own.
In production they are unset, and the instance role supplies credentials through the
instance metadata service.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.config import Config

# Long polls wait up to 20 s, so reads must be allowed longer than that.
CLIENT_CONFIG = Config(
    connect_timeout=2,
    read_timeout=25,
    retries={"max_attempts": 3, "mode": "standard"},
)


@dataclass(frozen=True)
class Settings:
    queue_name: str = "stepsolve-jobs"
    table_name: str = "stepsolve-jobs"
    # How long a received job stays hidden from other workers, and how long a claim
    # lasts. Longer than the sandbox's wall-clock limit, so a live job never expires.
    visibility_s: int = 30
    # A job still queued or running this long after its last update has been lost
    # (every delivery failed); the next request for it starts over.
    stale_s: int = 120
    max_receives: int = 3  # deliveries before SQS moves a job to the dead-letter queue
    # Phase 7: requests for model-proposed methods. Its dead letters share the jobs DLQ.
    ai_queue_name: str = "stepsolve-ai"
    ai_visibility_s: int = 90  # a request can wait out a slow model call and a retry

    @staticmethod
    def from_env() -> Settings:
        env = os.environ.get
        return Settings(
            queue_name=env("QUEUE_NAME", "stepsolve-jobs"),
            table_name=env("JOBS_TABLE", "stepsolve-jobs"),
            visibility_s=int(env("JOB_VISIBILITY_S", "30")),
            stale_s=int(env("JOB_STALE_S", "120")),
            max_receives=int(env("JOB_MAX_RECEIVES", "3")),
            ai_queue_name=env("AI_QUEUE_NAME", "stepsolve-ai"),
            ai_visibility_s=int(env("AI_VISIBILITY_S", "90")),
        )

    @property
    def dlq_name(self) -> str:
        return f"{self.queue_name}-dlq"


def client(service: str) -> Any:
    return boto3.session.Session().client(service, config=CLIENT_CONFIG)

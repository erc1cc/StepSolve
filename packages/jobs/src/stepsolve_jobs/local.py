"""Create the queues (jobs, AI requests), their dead-letter queue and the jobs table on
the local stand-ins (ElasticMQ, DynamoDB Local) or on moto in tests. Safe to run again.

In AWS, Terraform creates these (infra/queue.tf) with the same settings; this exists so
`make up` needs no AWS account. Run: python -m stepsolve_jobs.local
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

from botocore.exceptions import ClientError, EndpointConnectionError

from stepsolve_jobs.config import Settings, client


def ensure_queues(sqs: Any, s: Settings) -> str:
    dlq_url = sqs.create_queue(QueueName=s.dlq_name)["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"][
        "QueueArn"
    ]
    redrive = json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": str(s.max_receives)})
    url: str = sqs.create_queue(
        QueueName=s.queue_name,
        Attributes={"VisibilityTimeout": str(s.visibility_s), "RedrivePolicy": redrive},
    )["QueueUrl"]
    sqs.create_queue(
        QueueName=s.ai_queue_name,
        Attributes={"VisibilityTimeout": str(s.ai_visibility_s), "RedrivePolicy": redrive},
    )
    return url


def ensure_table(dynamodb: Any, s: Settings) -> None:
    try:
        dynamodb.create_table(
            TableName=s.table_name,
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceInUseException":
            raise
    dynamodb.get_waiter("table_exists").wait(TableName=s.table_name)
    try:
        dynamodb.update_time_to_live(
            TableName=s.table_name,
            TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"},
        )
    except ClientError as exc:  # already on
        if exc.response["Error"]["Code"] != "ValidationException":
            raise


def main() -> int:
    if not (os.environ.get("AWS_ENDPOINT_URL_SQS") and os.environ.get("AWS_ENDPOINT_URL_DYNAMODB")):
        print("No local endpoints set: not creating anything in real AWS", file=sys.stderr)
        return 2
    s = Settings.from_env()
    for attempt in range(30):
        try:
            ensure_queues(client("sqs"), s)
            ensure_table(client("dynamodb"), s)
            break
        except (EndpointConnectionError, ConnectionError):
            if attempt == 29:
                raise
            time.sleep(1)
    print(f"queues {s.queue_name}, {s.ai_queue_name}, {s.dlq_name}; table {s.table_name} ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

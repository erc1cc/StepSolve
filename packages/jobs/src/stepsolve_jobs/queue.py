"""The SQS job queue: send, receive, delete, and how many jobs are waiting."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Message:
    body: str
    receipt: str
    receives: int  # 1 on the first delivery


class JobQueue:
    # Depth is asked for on every cache miss; SQS's own figure is approximate and a
    # second old anyway, so one answer is reused for this long.
    DEPTH_TTL_S = 2.0

    def __init__(self, sqs: Any, name: str) -> None:
        self.sqs = sqs
        self.url: str = sqs.get_queue_url(QueueName=name)["QueueUrl"]
        self._depth: tuple[float, int] | None = None

    def send(self, body: str) -> None:
        self.sqs.send_message(QueueUrl=self.url, MessageBody=body)
        self._depth = None

    def receive(self, max_messages: int, wait_s: int) -> list[Message]:
        if max_messages <= 0:
            return []
        resp = self.sqs.receive_message(
            QueueUrl=self.url,
            MaxNumberOfMessages=min(max_messages, 10),
            WaitTimeSeconds=wait_s,
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        return [
            Message(
                m["Body"],
                m["ReceiptHandle"],
                int(m.get("Attributes", {}).get("ApproximateReceiveCount", "1")),
            )
            for m in resp.get("Messages", [])
        ]

    def delete(self, receipt: str) -> None:
        self.sqs.delete_message(QueueUrl=self.url, ReceiptHandle=receipt)

    def retry_in(self, receipt: str, seconds: int) -> None:
        """Hand the message out again after ``seconds`` (0: right away)."""
        self.sqs.change_message_visibility(
            QueueUrl=self.url, ReceiptHandle=receipt, VisibilityTimeout=seconds
        )

    def depth(self) -> int:
        """Jobs waiting plus jobs being worked on (approximate, cached briefly)."""
        now = time.monotonic()
        if self._depth is not None and now - self._depth[0] < self.DEPTH_TTL_S:
            return self._depth[1]
        attrs = self.sqs.get_queue_attributes(
            QueueUrl=self.url,
            AttributeNames=[
                "ApproximateNumberOfMessages",
                "ApproximateNumberOfMessagesNotVisible",
            ],
        )["Attributes"]
        n = int(attrs["ApproximateNumberOfMessages"]) + int(
            attrs["ApproximateNumberOfMessagesNotVisible"]
        )
        self._depth = (now, n)
        return n

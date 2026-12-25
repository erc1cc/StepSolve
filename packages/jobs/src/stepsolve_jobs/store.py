"""Job state in DynamoDB. Every change is a conditional write, so two API requests or
two workers racing on the same job can't both win.

One item per job, keyed by ``id``:

    state        queued | running | done | failed
    latex        the problem as first submitted
    attempts     claims so far
    owner        the worker holding the claim, while running
    lease_until  when that claim lapses (epoch seconds)
    error        why it failed
    answer       the gzipped Answer JSON, once finished
    created_at, updated_at, expires_at (the table's TTL attribute: one day)
"""

from __future__ import annotations

import gzip
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import ClientError

from stepsolve_jobs.contract import Answer, Job, State

TTL_S = 24 * 3600


@dataclass(frozen=True)
class JobRecord:
    id: str
    state: State
    attempts: int
    owner: str | None
    lease_until: float
    updated_at: float
    answer: Answer | None

    def in_flight(self) -> bool:
        return self.state in (State.QUEUED, State.RUNNING)


def _conditional_failed(exc: ClientError) -> bool:
    code: str = exc.response.get("Error", {}).get("Code", "")
    return code == "ConditionalCheckFailedException"


class JobStore:
    def __init__(
        self,
        dynamodb: Any,
        table: str,
        stale_s: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.db = dynamodb
        self.table = table
        self.stale_s = stale_s
        self.clock = clock

    def create(self, job: Job) -> bool:
        """Record a new queued job. False if the job already exists and is live (done,
        failed, or still in flight): the caller joins it instead of sending another.
        A job stuck in flight past ``stale_s`` was lost and is started over."""
        now = self.clock()
        try:
            self.db.put_item(
                TableName=self.table,
                Item={
                    "id": {"S": job.id},
                    "state": {"S": State.QUEUED},
                    "latex": {"S": job.latex},
                    "attempts": {"N": "0"},
                    "created_at": {"N": f"{now:.3f}"},
                    "updated_at": {"N": f"{now:.3f}"},
                    "expires_at": {"N": str(int(now) + TTL_S)},
                },
                ConditionExpression=(
                    "attribute_not_exists(id) OR "
                    "(#s IN (:queued, :running) AND updated_at < :stale)"
                ),
                ExpressionAttributeNames={"#s": "state"},
                ExpressionAttributeValues={
                    ":queued": {"S": State.QUEUED},
                    ":running": {"S": State.RUNNING},
                    ":stale": {"N": f"{now - self.stale_s:.3f}"},
                },
            )
        except ClientError as exc:
            if _conditional_failed(exc):
                return False
            raise
        return True

    def abandon(self, job_id: str) -> None:
        """Undo ``create`` when the job couldn't be sent, so the next request retries at
        once instead of waiting for a job nobody received. Only an untouched job goes."""
        try:
            self.db.delete_item(
                TableName=self.table,
                Key={"id": {"S": job_id}},
                ConditionExpression="#s = :queued AND attempts = :zero",
                ExpressionAttributeNames={"#s": "state"},
                ExpressionAttributeValues={":queued": {"S": State.QUEUED}, ":zero": {"N": "0"}},
            )
        except ClientError as exc:
            if not _conditional_failed(exc):
                raise

    def get(self, job_id: str) -> JobRecord | None:
        item = self.db.get_item(
            TableName=self.table, Key={"id": {"S": job_id}}, ConsistentRead=True
        )
        return _record(item["Item"]) if "Item" in item else None

    def stale(self, record: JobRecord) -> bool:
        return record.in_flight() and record.updated_at < self.clock() - self.stale_s

    def claim(self, job_id: str, worker: str, lease_s: int) -> bool:
        """Take a queued job, or a running one whose claim has lapsed (its worker died)."""
        now = self.clock()
        try:
            self.db.update_item(
                TableName=self.table,
                Key={"id": {"S": job_id}},
                UpdateExpression=(
                    "SET #s = :running, #o = :me, lease_until = :lease, updated_at = :now "
                    "ADD attempts :one"
                ),
                ConditionExpression=("#s = :queued OR (#s = :running AND lease_until < :now)"),
                ExpressionAttributeNames={"#s": "state", "#o": "owner"},
                ExpressionAttributeValues={
                    ":running": {"S": State.RUNNING},
                    ":queued": {"S": State.QUEUED},
                    ":me": {"S": worker},
                    ":lease": {"N": f"{now + lease_s:.3f}"},
                    ":now": {"N": f"{now:.3f}"},
                    ":one": {"N": "1"},
                },
            )
        except ClientError as exc:
            if _conditional_failed(exc):
                return False
            raise
        return True

    def release(self, job_id: str, worker: str) -> None:
        """Give a claimed job back (its sandbox crashed) so the next delivery can run it."""
        self._update_owned(
            job_id,
            worker,
            "SET #s = :queued, updated_at = :now REMOVE #o, lease_until",
            {":queued": {"S": State.QUEUED}},
        )

    def finish(self, job_id: str, worker: str, answer: Answer) -> bool:
        """Record the answer. False if this worker no longer holds the claim (it lapsed
        and another worker took over); that worker will record the same answer."""
        state = State.DONE if answer.ok else State.FAILED
        values: dict[str, Any] = {
            ":state": {"S": state},
            ":answer": {"B": gzip.compress(answer.encode().encode(), compresslevel=6)},
        }
        expr = "SET #s = :state, answer = :answer, updated_at = :now"
        if answer.error:
            expr += ", #e = :error"
            values[":error"] = {"S": answer.error}
        return self._update_owned(job_id, worker, expr + " REMOVE #o, lease_until", values)

    def _update_owned(self, job_id: str, worker: str, expr: str, values: dict[str, Any]) -> bool:
        names = {"#s": "state", "#o": "owner"}
        if "#e" in expr:
            names["#e"] = "error"
        try:
            self.db.update_item(
                TableName=self.table,
                Key={"id": {"S": job_id}},
                UpdateExpression=expr,
                ConditionExpression="#o = :me",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={
                    **values,
                    ":me": {"S": worker},
                    ":now": {"N": f"{self.clock():.3f}"},
                },
            )
        except ClientError as exc:
            if _conditional_failed(exc):
                return False
            raise
        return True


def _record(item: dict[str, Any]) -> JobRecord:
    raw = item.get("answer", {}).get("B")
    return JobRecord(
        id=item["id"]["S"],
        state=State(item["state"]["S"]),
        attempts=int(item.get("attempts", {}).get("N", "0")),
        owner=item.get("owner", {}).get("S"),
        lease_until=float(item.get("lease_until", {}).get("N", "0")),
        updated_at=float(item["updated_at"]["N"]),
        answer=Answer.decode(gzip.decompress(raw)) if raw else None,
    )

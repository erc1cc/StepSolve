"""How much faster do more solver machines clear a queue? The same number of new problems,
solved by one machine and then by several.

    make fleet-demo-local   containers on this computer, one CPU each; free
    make fleet-demo         Fargate machines on AWS, after `make fleet-on` (DEPLOY.md, Phase 10)

The machines are stopped at the end, however this ends. Should this computer die halfway,
they stop by themselves after five minutes without work.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Protocol

import boto3

from stepsolve_core import canonicalize, parse
from stepsolve_core.jobs import solution_key, solver_fingerprint
from stepsolve_jobs.config import Settings
from stepsolve_jobs.contract import Job
from stepsolve_jobs.local import ensure_queues, ensure_table
from stepsolve_jobs.store import JobStore

ROOT = Path(__file__).parents[1]
MAX_MACHINES = 8
READY = "sandboxed workers ready"
START_S, SOLVE_S = 300, 600  # give up after this long

# Keep in step with the task definition in infra/fleet.tf.
DOCKER_ENV = {
    "AWS_ENDPOINT_URL_SQS": "http://elasticmq:9324",
    "AWS_ENDPOINT_URL_DYNAMODB": "http://dynamodb:8000",
    "AWS_ACCESS_KEY_ID": "local",
    "AWS_SECRET_ACCESS_KEY": "local",
    "AWS_DEFAULT_REGION": "us-east-2",
    "QUEUE_NAME": "stepsolve-demo",
    "JOBS_TABLE": "stepsolve-demo",
    "REDIS_URL": "none",
    "AI": "off",
    "POOL_SIZE": "2",
    "EXIT_WHEN_IDLE_S": "300",
}


class Fleet(Protocol):
    sqs: Any
    dynamodb: Any
    queue: str
    table: str

    def add(self, n: int) -> None: ...
    def ready(self) -> int: ...
    def alive(self) -> int: ...
    def stop(self) -> None: ...


def run(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()  # noqa: S603


class Docker:
    """Stand-ins for Fargate's machines: one CPU, no root, no capabilities, no cgroups."""

    def __init__(self) -> None:
        def local(service: str, port: int) -> Any:
            return boto3.client(
                service,
                endpoint_url=f"http://localhost:{port}",
                region_name="us-east-2",
                aws_access_key_id="local",
                aws_secret_access_key="local",  # noqa: S106 - the stand-ins ignore it
            )

        self.sqs, self.dynamodb = local("sqs", 9324), local("dynamodb", 8001)
        self.queue = self.table = "stepsolve-demo"
        s = Settings(
            queue_name=self.queue, table_name=self.table, ai_queue_name="stepsolve-demo-ai"
        )
        ensure_queues(self.sqs, s)
        ensure_table(self.dynamodb, s)
        self.ids: list[str] = []

    def add(self, n: int) -> None:
        env = [arg for k, v in DOCKER_ENV.items() for arg in ("-e", f"{k}={v}")]
        for _ in range(n):
            self.ids.append(
                run(
                    "docker", "run", "-d", "--rm", "--network", "stepsolve_default",
                    "--name", f"stepsolve-fleet-{uuid.uuid4().hex[:8]}",
                    "--cpus", "1", "--memory", "2g", "--user", "10001", "--cap-drop", "ALL",
                    "--read-only", *env, "stepsolve-worker",
                )
            )  # fmt: skip

    def ready(self) -> int:
        return sum(
            READY in subprocess.run(["docker", "logs", i], capture_output=True, text=True).stderr  # noqa: S603, S607, PLW1510
            for i in self.ids
        )

    def alive(self) -> int:
        running = run("docker", "ps", "-q", "--no-trunc").split()
        return sum(i in running for i in self.ids)

    def stop(self) -> None:
        if self.ids:
            subprocess.run(["docker", "stop", "-t", "5", *self.ids], capture_output=True)  # noqa: S603, S607, PLW1510


class Fargate:
    def __init__(self, about: dict[str, str]) -> None:
        session = boto3.session.Session(region_name=about["region"])
        self.sqs, self.dynamodb = session.client("sqs"), session.client("dynamodb")
        self.ecs, self.logs = session.client("ecs"), session.client("logs")
        self.about = about
        self.queue, self.table = about["queue"], about["table"]
        self.since = int(time.time() * 1000)
        self.ids: list[str] = []

    def add(self, n: int) -> None:
        resp = self.ecs.run_task(
            cluster=self.about["cluster"],
            taskDefinition=self.about["task"],
            launchType="FARGATE",
            count=n,
            networkConfiguration={
                "awsvpcConfiguration": {
                    "subnets": [self.about["subnet"]],
                    "securityGroups": [self.about["security_group"]],
                    "assignPublicIp": "ENABLED",  # the way out: there is no NAT gateway
                }
            },
        )
        self.ids += [t["taskArn"] for t in resp["tasks"]]
        if resp["failures"]:
            raise SystemExit(f"AWS couldn't start every machine: {resp['failures'][0]['reason']}")

    def ready(self) -> int:
        pages = self.logs.get_paginator("filter_log_events").paginate(
            logGroupName=self.about["log_group"], startTime=self.since, filterPattern=f'"{READY}"'
        )
        said = {e["logStreamName"].rsplit("/", 1)[-1] for page in pages for e in page["events"]}
        return sum(i.rsplit("/", 1)[-1] in said for i in self.ids)

    def alive(self) -> int:
        tasks = self.ecs.describe_tasks(cluster=self.about["cluster"], tasks=self.ids)["tasks"]
        stopped = [t for t in tasks if t["lastStatus"] == "STOPPED"]
        for t in stopped:
            print(f"  a machine stopped: {t.get('stoppedReason', 'no reason given')}")
        return len(self.ids) - len(stopped)

    def stop(self) -> None:
        for i in self.ids:
            try:
                self.ecs.stop_task(cluster=self.about["cluster"], task=i, reason="demo over")
            except Exception as exc:  # noqa: BLE001 - try the others too
                print(f"  couldn't stop {i}: {exc}. It stops by itself when idle.", file=sys.stderr)


def problems(n: int) -> list[Job]:
    """New every time, so nothing is answered from an earlier run."""
    shapes: list[Callable[[int, int], str]] = [
        lambda a, c: rf"\int x^2 e^{{{a}x}} + {c}\,dx",
        lambda a, c: rf"\int_0^{a} x \sin x + {c}\,dx",
        lambda a, c: rf"\frac{{d}}{{dx}} x^{a} \sin x + {c}x",
        lambda a, c: f"{a}x+y+z={c}, x-y+z=2, x+2y-z=1",
    ]
    seed = uuid.uuid4().int % 10**6 * 1000
    jobs = []
    for i in range(n):
        latex = shapes[i % len(shapes)](2 + i % 5, seed + i)
        tree = parse(latex)
        jobs.append(Job(solution_key(tree), latex, canonicalize(tree).hash, solver_fingerprint()))
    return jobs


def clear(fleet: Fleet, jobs: list[Job]) -> float:
    """Seconds from the first message sent to the last problem solved."""
    store = JobStore(fleet.dynamodb, fleet.table, stale_s=3600)
    url = fleet.sqs.get_queue_url(QueueName=fleet.queue)["QueueUrl"]
    with ThreadPoolExecutor(8) as pool:
        if not all(pool.map(store.create, jobs)):
            raise SystemExit("a problem was already in the table")
    started = time.monotonic()
    for i in range(0, len(jobs), 10):
        batch = [{"Id": str(k), "MessageBody": j.encode()} for k, j in enumerate(jobs[i : i + 10])]
        if fleet.sqs.send_message_batch(QueueUrl=url, Entries=batch).get("Failed"):
            raise SystemExit("the queue refused some problems")
    left = {j.id for j in jobs}
    failed = 0
    while left:
        if time.monotonic() - started > SOLVE_S:
            raise SystemExit(f"{len(left)} problems still unsolved after {SOLVE_S} s")
        time.sleep(0.5)
        ids = list(left)
        for i in range(0, len(ids), 100):
            keys = [{"id": {"S": x}} for x in ids[i : i + 100]]
            found = fleet.dynamodb.batch_get_item(
                RequestItems={
                    fleet.table: {
                        "Keys": keys,
                        "ProjectionExpression": "id, #s",
                        "ExpressionAttributeNames": {"#s": "state"},
                    }
                }
            )["Responses"][fleet.table]
            for item in found:
                if item["state"]["S"] in ("done", "failed"):
                    left.discard(item["id"]["S"])
                    failed += item["state"]["S"] == "failed"
    if failed:
        print(f"  {failed} problems failed")
    return time.monotonic() - started


def wait_ready(fleet: Fleet, n: int) -> None:
    deadline = time.monotonic() + START_S
    while fleet.ready() < n:
        if fleet.alive() < n or time.monotonic() > deadline:
            raise SystemExit("the machines didn't start: look at their logs")
        time.sleep(2)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--machines", type=int, default=4)
    ap.add_argument("--problems", type=int, default=400)
    args = ap.parse_args()
    if not 2 <= args.machines <= MAX_MACHINES:
        raise SystemExit(f"--machines must be from 2 to {MAX_MACHINES}")
    if args.local:
        fleet: Fleet = Docker()
    else:
        about = json.loads(run("terraform", f"-chdir={ROOT / 'infra'}", "output", "-json") or "{}")
        value = about.get("demo_fleet", {}).get("value")
        if not value:
            raise SystemExit("The demo fleet is off. Turn it on with: make fleet-on")
        fleet = Fargate(value)

    times: list[tuple[int, float]] = []
    try:
        running = 0
        for size in (1, args.machines):
            print(f"Starting {size - running} machine(s)...", flush=True)
            fleet.add(size - running)
            running = size
            wait_ready(fleet, size)
            clear(fleet, problems(8 * size))  # the first solves are slower: not counted
            print(f"{args.problems} problems for {size} machine(s)...", flush=True)
            times.append((size, clear(fleet, problems(args.problems))))
    finally:
        print("Stopping the machines...", flush=True)
        fleet.stop()

    print("\nmachines   seconds   problems/s   speedup")
    for size, s in times:
        print(f"{size:8}{s:10.1f}{args.problems / s:13.1f}{times[0][1] / s:9.1f}x")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Worker entry point: the sandboxed solver pool, fed from Redis.

One thread on purpose: the pool forks workers, and forking a multi-threaded process is
unsafe. So the heartbeat, the job intake and the pool all share this one loop.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import time
from typing import Any

import redis

from stepsolve_core.jobs import QUEUE, REPLY_TTL_S, SANDBOX_STATUS_PREFIX
from stepsolve_sandbox import JobResult, Limits, Pool
from stepsolve_worker.heartbeat import HEARTBEAT_INTERVAL_S, HEARTBEAT_TTL_S, beat
from stepsolve_worker.solver import handle, warm

log = logging.getLogger("stepsolve.worker")


def limits_from_env() -> Limits:
    env = os.environ.get
    return Limits(
        memory_mb=int(env("SANDBOX_MEMORY_MB", "512")),
        address_space_mb=int(env("SANDBOX_ADDRESS_SPACE_MB", "1536")),
        cpu_seconds=int(env("SANDBOX_CPU_SECONDS", "5")),
        wall_seconds=float(env("SANDBOX_WALL_SECONDS", "10")),
        recycle_after=int(env("SANDBOX_RECYCLE_AFTER", "200")),
    )


class Worker:
    def __init__(self, client: Any, pool: Pool, worker_id: str) -> None:
        self.client = client
        self.pool = pool
        self.worker_id = worker_id
        self.replies: dict[str, str] = {}
        self.last_beat = 0.0
        self.stopping = False

    def step(self) -> None:
        """One turn of the loop: heartbeat, take a job if a worker is free, collect."""
        now = time.time()
        if now - self.last_beat >= HEARTBEAT_INTERVAL_S:
            self.heartbeat(now)
        if self.pool.idle() > 0 and not self.stopping:
            busy = len(self.replies) > 0
            item = self.client.blpop([QUEUE], timeout=0.05 if busy else 0.5)
            if item is not None:
                self.accept(item[1])
        for result in self.pool.poll(0.02):
            self.reply(result)

    def accept(self, raw: bytes | str) -> None:
        try:
            job = json.loads(raw)
            job_id, reply, latex = str(job["id"]), str(job["reply"]), job["latex"]
        except (ValueError, KeyError, TypeError):
            log.warning("dropping malformed job")
            return
        self.replies[job_id] = reply
        self.pool.submit(job_id, {"latex": latex})

    def reply(self, result: JobResult) -> None:
        key = self.replies.pop(result.job_id, None)
        if key is None:
            return
        body = {"ok": result.ok, "value": result.value, "error": result.error, "ms": result.ms}
        pipe = self.client.pipeline()
        pipe.rpush(key, json.dumps(body))
        pipe.expire(key, REPLY_TTL_S)
        pipe.execute()
        log.info(
            "job %s %s in %.0f ms", result.job_id, "ok" if result.ok else result.error, result.ms
        )

    def heartbeat(self, now: float) -> None:
        try:
            beat(self.client, self.worker_id, now)
            self.client.set(
                f"{SANDBOX_STATUS_PREFIX}{self.worker_id}",
                json.dumps(self.pool.status()),
                ex=HEARTBEAT_TTL_S,
            )
            self.last_beat = now
        except redis.RedisError as exc:
            log.warning("heartbeat failed: %s", exc)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    client = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    pool = Pool(
        handle, size=int(os.environ.get("POOL_SIZE", "2")), limits=limits_from_env(), warm=warm
    )
    t0 = time.perf_counter()
    pool.start()
    log.info(
        "worker %s: %d sandboxed workers ready in %.1f s (%s)",
        worker_id,
        pool.size,
        time.perf_counter() - t0,
        ", ".join(pool.status()["protections"]),
    )
    worker = Worker(client, pool, worker_id)

    def stop(*_: object) -> None:
        worker.stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not worker.stopping or worker.replies:
        try:
            worker.step()
        except redis.RedisError as exc:
            log.warning("redis error: %s", exc)
            time.sleep(1)
    pool.close()
    log.info("worker %s stopped", worker_id)


if __name__ == "__main__":
    main()

"""Worker entry point. Phase 1: heartbeat only; solving arrives in phase 3."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time

import redis

from stepsolve_worker.heartbeat import HEARTBEAT_INTERVAL_S, beat

log = logging.getLogger("stepsolve.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    client = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    log.info("worker %s started", worker_id)
    while not stop.is_set():
        try:
            beat(client, worker_id, time.time())
        except redis.RedisError as exc:
            log.warning("heartbeat failed: %s", exc)
        stop.wait(HEARTBEAT_INTERVAL_S)
    log.info("worker %s stopping", worker_id)


if __name__ == "__main__":
    main()

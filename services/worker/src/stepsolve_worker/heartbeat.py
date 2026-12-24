"""Worker heartbeat: a Redis key with a TTL, refreshed while the worker is alive.

The API's readiness check counts these keys. A worker that dies stops refreshing,
and its key expires on its own, so no cleanup is needed.
"""

from __future__ import annotations

from typing import Protocol

HEARTBEAT_PREFIX = "worker:heartbeat:"
HEARTBEAT_TTL_S = 15
HEARTBEAT_INTERVAL_S = 5


class KeyValue(Protocol):
    def set(self, name: str, value: str, ex: int) -> object: ...


def heartbeat_key(worker_id: str) -> str:
    return f"{HEARTBEAT_PREFIX}{worker_id}"


def beat(store: KeyValue, worker_id: str, now: float) -> None:
    store.set(heartbeat_key(worker_id), f"{now:.3f}", ex=HEARTBEAT_TTL_S)

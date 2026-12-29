"""Usage events (phase 9): what happened, never what was asked or by whom.

``SCHEMA`` is the whole of what can be recorded. Every field is a choice from a list, a
short method id, a bounded number or a yes/no, so a problem's text, an IP address or a name
can't end up here, even by mistake or from a page someone tampered with.

A failure to record is logged and forgotten: statistics never get in a student's way.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

log = logging.getLogger("stepsolve.events")

# stepsolve_core.canonical.classify's answers. "other": a kind added there but not here yet.
KINDS = frozenset(
    {
        "indefinite_integral", "definite_integral", "double_integral", "derivative", "limit",
        "equation", "system", "linear_system", "determinant", "inverse", "transpose", "rref",
        "rank", "nullspace", "eigenvalues", "eigenvectors", "matrix_expression", "expression",
        "other",
    }
)  # fmt: skip
INPUTS = frozenset({"typed", "example", "recent", "link", "picture", "phone", "voice", "other"})
READ_INPUTS = frozenset({"picture", "phone", "voice", "other"})
CACHES = frozenset({"solved", "redis", "postgres", "dynamodb", "other"})
OUTCOMES = frozenset(
    {
        "ok", "queued", "failed", "parse", "busy", "unavailable", "timeout", "cpu_limit",
        "memory_limit", "bad_image", "too_large", "cut_off", "nothing_found", "nothing_heard",
        "voice_failed", "read_failed", "paused", "rate_limited", "other",
    }
)  # fmt: skip
MODES = frozenset({"step", "all", "other"})
METHOD = re.compile(r"[a-z][a-z0-9_]{0,39}")
MS = (0.0, 120_000.0)
COUNT = (0, 100)

SCHEMA: dict[str, dict[str, Any]] = {
    # From the API
    "solve": {"kind": KINDS, "outcome": OUTCOMES, "cache": CACHES, "ms": MS},
    "read": {"input": READ_INPUTS, "outcome": OUTCOMES, "count": COUNT, "ms": MS},
    # From the worker
    "job": {"kind": KINDS, "outcome": OUTCOMES, "count": COUNT, "ms": MS},
    "ai_check": {"kind": KINDS, "passed": COUNT, "rejected": COUNT},
    # From the page. ``edited``: the student changed what was read before solving it.
    "ask": {
        "input": INPUTS, "edited": bool, "kind": KINDS, "outcome": OUTCOMES, "cache": CACHES,
        "ms": MS,
    },
    # One method's walkthrough, sent when it closes: the furthest step seen, of how many.
    "walk": {"kind": KINDS, "method": METHOD, "mode": MODES, "reached": COUNT, "steps": COUNT},
}  # fmt: skip
PAGE_EVENTS = frozenset({"ask", "walk"})


def clean(name: str, data: dict[str, Any]) -> dict[str, Any]:
    """The event's known fields. ValueError if the event or a value isn't allowed; an
    unlisted choice becomes "other"; missing (None) and unknown fields are left out."""
    fields = SCHEMA.get(name)
    if fields is None:
        raise ValueError(f"unknown event {name!r}")
    out: dict[str, Any] = {}
    for key, rule in fields.items():
        value = data.get(key)
        if value is None:
            continue
        if isinstance(rule, frozenset):
            out[key] = value if isinstance(value, str) and value in rule else "other"
        elif rule is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{name}.{key} must be true or false")
            out[key] = value
        elif isinstance(rule, re.Pattern):
            if not isinstance(value, str) or not rule.fullmatch(value):
                raise ValueError(f"{name}.{key} isn't a method id")
            out[key] = value
        else:
            low, high = rule
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            if not number or not low <= value <= high:
                raise ValueError(f"{name}.{key} must be a number from {low} to {high}")
            out[key] = int(value) if isinstance(low, int) else round(float(value), 1)
    return out


def event(name: str, data: dict[str, Any], visit: str | None = None) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),  # so that writing it twice stores it once
        "at": datetime.now(UTC).isoformat(),
        "name": name,
        "visit": visit,
        "data": clean(name, data),
    }


class Runs(Protocol):
    def run(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]: ...


def save(db: Runs, events: list[dict[str, Any]]) -> None:
    db.run(
        "INSERT INTO events (id, at, name, visit, data)"
        " SELECT id, at, name, visit, data FROM jsonb_to_recordset(%s::jsonb)"
        " AS e(id uuid, at timestamptz, name text, visit uuid, data jsonb)"
        " ON CONFLICT (id) DO NOTHING",
        (json.dumps(events),),
    )


def save_one(db: Runs, name: str, **data: Any) -> None:
    """Straight to Postgres, for the worker, which must not start threads."""
    try:
        save(db, [event(name, data)])
    except Exception as exc:  # noqa: BLE001 - see the module's docstring
        log.warning("event %s not saved: %s", name, exc)


class Recorder:
    """Saves events from a thread of its own, a batch at a time, so recording one costs a
    request nothing. If Postgres is away for long, the newest events are dropped."""

    BATCH = 200
    TRIES = 3

    def __init__(self, db: Runs, every_s: float = 1.0, capacity: int = 2000) -> None:
        self.db = db
        self.every_s = every_s
        self.waiting: queue.Queue[dict[str, Any]] = queue.Queue(capacity)
        self.closing = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def record(self, name: str, visit: str | None = None, **data: Any) -> None:
        try:
            self.waiting.put_nowait(event(name, data, visit))
        except queue.Full:
            log.warning("too many events waiting; dropped one")
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("event not recorded: %s", exc)
            return
        with self._lock:
            if self._thread is None and not self.closing.is_set():
                self._thread = threading.Thread(target=self._loop, name="events", daemon=True)
                self._thread.start()

    def _loop(self) -> None:
        while not self.closing.wait(self.every_s):
            self.flush()

    def flush(self) -> None:
        while batch := self._take():
            for attempt in range(self.TRIES):
                try:
                    save(self.db, batch)
                    break
                except Exception as exc:  # noqa: BLE001
                    log.warning("%d events not saved (%s)", len(batch), exc)
                    if attempt < self.TRIES - 1:
                        time.sleep(self.every_s)

    def _take(self) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        while len(batch) < self.BATCH:
            try:
                batch.append(self.waiting.get_nowait())
            except queue.Empty:
                break
        return batch

    def close(self) -> None:
        """Save what is waiting; called as the API shuts down."""
        self.closing.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.flush()

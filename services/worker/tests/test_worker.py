"""The worker loop with a fake Redis, and the real solver handler in a real pool."""

from __future__ import annotations

import json
from typing import Any

from stepsolve_core.jobs import QUEUE
from stepsolve_sandbox import Limits, Pool
from stepsolve_worker.main import Worker
from stepsolve_worker.solver import handle


class FakeRedis:
    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}
        self.kv: dict[str, str] = {}

    def blpop(self, keys: list[str], timeout: float) -> tuple[str, str] | None:
        for k in keys:
            if self.lists.get(k):
                return k, self.lists[k].pop(0)
        return None

    def rpush(self, key: str, value: str) -> None:
        self.lists.setdefault(key, []).append(value)

    def set(self, key: str, value: str, ex: int) -> None:
        self.kv[key] = value

    def expire(self, key: str, ttl: int) -> None:
        pass

    def pipeline(self) -> FakeRedis:
        return self

    def execute(self) -> None:
        pass


def test_handler_solves_and_reports_parse_errors() -> None:
    out = handle({"latex": r"\int x e^x\,dx"})
    assert out["kind"] == "indefinite_integral" and out["methods"]
    bad = handle({"latex": r"\int x^2"})
    assert bad["methods"] == [] and bad["error"]
    assert handle({})["error"]


def test_loop_takes_jobs_and_replies() -> None:
    r = FakeRedis()
    pool = Pool(handle, size=1, limits=Limits(wall_seconds=20))
    pool.start()
    try:
        w = Worker(r, pool, "test")
        for i, latex in enumerate([r"x^2-5x+6=0", r"\frac{d}{dx} \sin x"]):
            r.rpush(QUEUE, json.dumps({"id": f"j{i}", "latex": latex, "reply": f"reply:{i}"}))
        r.rpush(QUEUE, "not json")
        for _ in range(400):
            w.step()
            if all(r.lists.get(f"reply:{i}") for i in range(2)):
                break
        answers: list[Any] = [json.loads(r.lists[f"reply:{i}"][0]) for i in range(2)]
        assert all(a["ok"] for a in answers)
        assert answers[0]["value"]["kind"] == "equation"
        assert answers[1]["value"]["kind"] == "derivative"
        assert "worker:heartbeat:test" in r.kv and "worker:sandbox:test" in r.kv
    finally:
        pool.close()

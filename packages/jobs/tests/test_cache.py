from __future__ import annotations

from typing import Any

import redis

from stepsolve_jobs.cache import FAILED_TTL_S, SOLVED_TTL_S, SolutionCache, cache_key
from stepsolve_jobs.contract import Answer

KEY = "c" * 64


class FakeRedis:
    def __init__(self, broken: bool = False) -> None:
        self.kv: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}
        self.broken = broken

    def get(self, key: str) -> Any:
        if self.broken:
            raise redis.ConnectionError("down")
        return self.kv.get(key)

    def set(self, key: str, value: Any, ex: int) -> None:
        if self.broken:
            raise redis.ConnectionError("down")
        self.kv[key], self.ttls[key] = value, ex

    def ttl(self, key: str) -> int:
        return self.ttls.get(key, -2)


class FakeDb:
    def __init__(self, rows: dict[str, tuple[dict[str, Any], float]]) -> None:
        self.rows = rows
        self.reads = 0

    def load_solution(self, key: str) -> tuple[dict[str, Any], float] | None:
        self.reads += 1
        return self.rows.get(key)

    def update_solution(self, key: str, body: dict[str, Any]) -> None:
        self.rows[key] = (body, self.rows[key][1])


def test_redis_first_then_postgres_which_refills_redis() -> None:
    r = FakeRedis()
    db = FakeDb({KEY: ({"kind": "equation"}, 9.0)})
    cache = SolutionCache(r, db)  # type: ignore[arg-type]
    answer, source = cache.get(KEY) or (None, None)
    assert source == "postgres" and answer == Answer(True, {"kind": "equation"}, None, 9.0)
    assert r.ttls[cache_key(KEY)] == SOLVED_TTL_S
    assert cache.get(KEY) == (answer, "redis")
    assert db.reads == 1


def test_failures_are_remembered_briefly() -> None:
    r = FakeRedis()
    cache = SolutionCache(r, None)
    cache.remember(KEY, Answer(False, None, "timeout", 10_000.0))
    assert r.ttls[cache_key(KEY)] == FAILED_TTL_S
    hit = cache.get(KEY)
    assert hit is not None and hit[0].error == "timeout"


def test_a_tier_that_is_down_is_a_miss() -> None:
    cache = SolutionCache(FakeRedis(broken=True), FakeDb({}))  # type: ignore[arg-type]
    assert cache.get(KEY) is None
    cache.remember(KEY, Answer(True, {}, None, 1.0))  # doesn't raise


def test_amend_rewrites_both_tiers_and_keeps_the_ttl() -> None:
    r = FakeRedis()
    db = FakeDb({KEY: ({"methods": [1]}, 3.0)})
    cache = SolutionCache(r, db)  # type: ignore[arg-type]
    cache.remember(KEY, Answer(True, {"methods": [1]}, None, 3.0), ttl_s=500)

    def add(body: dict[str, Any]) -> dict[str, Any]:
        return {**body, "methods": [*body["methods"], 2], "more": "done"}

    assert cache.amend(KEY, add)
    assert db.rows[KEY][0] == {"methods": [1, 2], "more": "done"}
    assert Answer.decode(r.kv[cache_key(KEY)]).value == {"methods": [1, 2], "more": "done"}
    assert r.ttls[cache_key(KEY)] == 500
    assert not SolutionCache(FakeRedis(), FakeDb({})).amend("d" * 64, add)  # type: ignore[arg-type]

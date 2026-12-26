"""Finished answers, fastest first: Redis, then Postgres.

Redis keeps every answer for a while, failures included (a problem that ran out of
time would run out again). Postgres keeps verified solutions for good; a Redis miss
that Postgres answers is copied back into Redis.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import redis

from stepsolve_jobs.contract import Answer
from stepsolve_jobs.db import Database

log = logging.getLogger("stepsolve.cache")

PREFIX = "solution:"
SOLVED_TTL_S = 7 * 24 * 3600
FAILED_TTL_S = 3600
# Written by a worker whose solver differs from the API's (mid-deploy): kept only long
# enough to answer the request that is waiting for it.
MISMATCH_TTL_S = 60


def cache_key(job_id: str) -> str:
    return f"{PREFIX}{job_id}"


class SolutionCache:
    def __init__(self, client: Any, db: Database | None) -> None:
        self.redis = client
        self.db = db

    def peek(self, job_id: str) -> Answer | None:
        """Redis only: cheap enough to call in a polling loop."""
        raw = self.redis.get(cache_key(job_id))
        return Answer.decode(raw) if raw else None

    def get(self, job_id: str) -> tuple[Answer, str] | None:
        """The answer and where it came from ("redis" or "postgres"), or None."""
        try:
            hit = self.peek(job_id)
            if hit is not None:
                return hit, "redis"
        except redis.RedisError as exc:
            log.warning("redis read failed: %s", exc)
        if self.db is None:
            return None
        try:
            row = self.db.load_solution(job_id)
        except Exception as exc:  # noqa: BLE001 - a cache tier being down is a miss
            log.warning("postgres read failed: %s", exc)
            return None
        if row is None:
            return None
        answer = Answer(True, row[0], None, row[1])
        self.remember(job_id, answer)
        return answer, "postgres"

    def remember(self, job_id: str, answer: Answer, ttl_s: int | None = None) -> None:
        ttl = ttl_s if ttl_s is not None else SOLVED_TTL_S if answer.ok else FAILED_TTL_S
        try:
            self.redis.set(cache_key(job_id), answer.encode(), ex=ttl)
        except redis.RedisError as exc:
            log.warning("redis write failed: %s", exc)

    def amend(self, job_id: str, change: Callable[[dict[str, Any]], dict[str, Any]]) -> bool:
        """Rewrite a stored solution (phase 7: methods a model proposed, once checked,
        join it). Postgres first, then Redis with the time it had left. False if neither
        tier has a solved answer for ``job_id``."""
        found = False
        if self.db is not None:
            try:
                row = self.db.load_solution(job_id)
                if row is not None:
                    self.db.update_solution(job_id, change(row[0]))
                    found = True
            except Exception as exc:  # noqa: BLE001 - Redis still gets the change
                log.warning("postgres amend failed: %s", exc)
        try:
            key = cache_key(job_id)
            raw = self.redis.get(key)
            answer = Answer.decode(raw) if raw else None
            if answer is not None and answer.ok and answer.value is not None:
                ttl = int(self.redis.ttl(key))
                amended = Answer(True, change(answer.value), None, answer.worker_ms)
                self.redis.set(key, amended.encode(), ex=ttl if ttl > 0 else SOLVED_TTL_S)
                found = True
        except redis.RedisError as exc:
            log.warning("redis amend failed: %s", exc)
        return found

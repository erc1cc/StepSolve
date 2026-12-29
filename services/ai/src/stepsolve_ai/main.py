"""AI service entry point: load the corpus, then work the AI queue.

One request at a time: a model call takes a few seconds and the site is small, so
order and the spending record stay simple. The corpus loads in a background thread on
start (this process never forks, so threads are fine here), and requests are served
meanwhile, without textbook passages until it is in.

Settings (environment): LLM=anthropic|bedrock|fake, ANTHROPIC_API_KEY, EMBEDDER=titan|hash,
CORPUS=full|sample|off, LLM_MONTHLY_CAP_USD (5), LLM_MODEL, LLM_EFFORT, LLM_REGION,
EMBED_REGION.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import threading
import time
from typing import Any

import redis

from stepsolve_ai.budget import Budget
from stepsolve_ai.llm import ClaudeModel, FakeModel, Model
from stepsolve_ai.service import AiService
from stepsolve_jobs.cache import SolutionCache
from stepsolve_jobs.config import Settings, client
from stepsolve_jobs.contract import AiRequest
from stepsolve_jobs.db import Database
from stepsolve_jobs.queue import JobQueue, Message
from stepsolve_rag.embed import Embedder
from stepsolve_rag.embed import from_env as embedder_from_env
from stepsolve_rag.ingest import ensure_loaded

log = logging.getLogger("stepsolve.ai")

WAIT_S = 10
RETRY_S = 15
HEARTBEAT_KEY = "ai:heartbeat"


def model_from_env() -> Model:
    provider = os.environ.get("LLM", "fake")
    if provider not in ("anthropic", "bedrock"):
        return FakeModel()
    if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
        log.warning(
            "LLM=anthropic but no ANTHROPIC_API_KEY: model calls will fail until "
            "/stepsolve/anthropic_api_key is in Parameter Store and the app is redeployed"
        )
    return ClaudeModel.from_env(provider)


def load_corpus(db: Database, embedder: Embedder, budget: Budget | None) -> None:
    mode = os.environ.get("CORPUS", "sample")
    if mode == "off":
        return
    for attempt in range(5):
        try:
            before = getattr(embedder, "tokens", 0)
            loaded = ensure_loaded(db, embedder, sample=mode == "sample")
            used = getattr(embedder, "tokens", 0) - before
            if used and budget is not None:
                budget.record(0, 0, used, calls=0)
            state = "loaded" if loaded.built else "already loaded"
            log.info(
                "corpus %s: %d passages %s in %.1f s",
                loaded.version,
                loaded.passages,
                state,
                loaded.seconds,
            )
            return
        except Exception as exc:  # noqa: BLE001 - retried; the service runs without it
            log.warning("corpus load failed (attempt %d): %s", attempt + 1, exc)
            time.sleep(30 * (attempt + 1))


class Loop:
    def __init__(
        self,
        service: AiService,
        queue: JobQueue,
        settings: Settings,
        status: Any,
        retry_s: int = RETRY_S,
    ) -> None:
        self.service = service
        self.retry_s = retry_s
        self.queue = queue
        self.settings = settings
        self.status = status
        self.stopping = False

    def step(self, wait_s: int = WAIT_S) -> None:
        with contextlib.suppress(redis.RedisError):
            self.status.set(HEARTBEAT_KEY, str(time.time()), ex=3 * WAIT_S)
        for m in self.queue.receive(1, wait_s):
            self.one(m)

    def one(self, m: Message) -> None:
        try:
            req = AiRequest.decode(m.body)
        except ValueError as exc:
            log.warning("dropping a malformed request: %s", exc)
            self.queue.delete(m.receipt)
            return
        try:
            outcome = self.service.handle(req)
        except Exception as exc:  # noqa: BLE001 - retried by SQS, then dead-lettered
            log.warning("job %s: %s (delivery %d)", req.job[:12], exc, m.receives)
            if m.receives >= self.settings.max_receives:
                self.service.give_up(req.job)  # the message goes to the dead-letter queue
            else:
                self.queue.retry_in(m.receipt, self.retry_s)
            return
        log.info("job %s: %s %s", req.job[:12], outcome.result, outcome.detail)
        self.queue.delete(m.receipt)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    settings = Settings.from_env()
    status = redis.Redis.from_url(
        os.environ.get("REDIS_URL", "redis://localhost:6379/0"), socket_timeout=5
    )
    url = os.environ.get("DATABASE_URL")
    db = Database(url) if url else None
    if db is not None:
        for attempt in range(30):
            try:
                db.migrate()
                break
            except Exception as exc:  # noqa: BLE001 - Postgres may still be starting
                if attempt == 29:
                    raise
                log.info("waiting for postgres: %s", exc)
                time.sleep(2)
    embedder = embedder_from_env()
    budget = Budget.from_env(db) if db is not None else None
    model = model_from_env()
    if db is not None:
        # Its own embedder, so the loading thread's token count is its own.
        threading.Thread(
            target=load_corpus, args=(db, embedder_from_env(), budget), name="corpus", daemon=True
        ).start()
    sqs = client("sqs")
    for attempt in range(30):
        try:
            ai_queue = JobQueue(sqs, settings.ai_queue_name)
            jobs = JobQueue(sqs, settings.queue_name)
            break
        except Exception as exc:  # noqa: BLE001 - the queues may not exist for a moment
            if attempt == 29:
                raise
            log.info("waiting for the queues: %s", exc)
            time.sleep(1)
    service = AiService(jobs, SolutionCache(status, db), db, model, embedder, budget, status)
    loop = Loop(service, ai_queue, settings, status)
    cap = budget.cap if budget is not None else "none"
    log.info("ai service: model %s, embedder %s, monthly cap $%s", model.name, embedder.name, cap)

    def stop(*_: object) -> None:
        loop.stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not loop.stopping:
        try:
            loop.step()
        except Exception as exc:  # noqa: BLE001 - a dependency blip must not kill the loop
            log.warning("loop error: %s: %s", type(exc).__name__, exc)
            time.sleep(1)
    log.info("ai service stopped")


if __name__ == "__main__":
    main()

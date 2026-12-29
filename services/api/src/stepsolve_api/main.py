"""FastAPI app: liveness, readiness, and solving through the cache and the job queue."""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import redis
from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from stepsolve_api.handoff import Handoffs
from stepsolve_api.limits import WINDOW_S, RateLimiter, client_ip
from stepsolve_api.readiness import (
    Check,
    cached,
    postgres_check,
    queue_check,
    redis_check,
    run_checks,
    table_check,
    workers_check,
)
from stepsolve_api.reading import LazyReading, Reading, reading_routes
from stepsolve_api.solving import (
    Busy,
    Jobs,
    LazyJobs,
    NotFound,
    Progress,
    Unavailable,
    job_service,
)
from stepsolve_api.status import Status, status_routes
from stepsolve_api.usage import Events, NoEvents, usage_routes
from stepsolve_api.voice import Minutes, voice_routes
from stepsolve_core import ParseError, canonicalize, parse
from stepsolve_core.canonical import classify
from stepsolve_core.jobs import (
    PROPOSAL_KINDS,
    SANDBOX_STATUS_PREFIX,
    solution_key,
    solver_fingerprint,
)
from stepsolve_core.lexer import MAX_INPUT_CHARS
from stepsolve_jobs.config import Settings
from stepsolve_jobs.contract import JOB_ID, Job
from stepsolve_jobs.db import Database
from stepsolve_jobs.events import Recorder

log = logging.getLogger("stepsolve.api")

ORIGIN_HEADER = "x-origin-verify"
DEFAULT_DATABASE_URL = "postgresql://stepsolve:stepsolve@localhost:5432/stepsolve"

# Sandbox outcomes -> (HTTP status, message for the student)
FAILURES = {
    "timeout": (422, "This problem took too long to solve."),
    "cpu_limit": (422, "This problem took too long to solve."),
    "memory_limit": (422, "This problem needs more memory than the solver allows."),
}


def redis_client(socket_timeout: float | None = 2) -> redis.Redis:
    return redis.Redis.from_url(
        os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        socket_timeout=socket_timeout,
        socket_connect_timeout=2,
    )


class SolveRequest(BaseModel):
    latex: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)


class Limits(BaseModel):
    """Requests per minute per IP. Polling is cheap (Redis, then one DynamoDB read).
    ``ai``: new problems per hour per IP that may also ask the model for methods (phase
    7); past it, the solver's own methods only. Cached problems don't count. ``read``:
    pictures per hour per IP, and ``voice``: recordings (phase 8)."""

    solve: int = 30
    poll: int = 600
    ai: int = 10
    read: int = 40
    voice: int = 20

    @staticmethod
    def from_env() -> Limits:
        return Limits(
            solve=int(os.environ.get("RATE_LIMIT_SOLVE", "30")),
            poll=int(os.environ.get("RATE_LIMIT_POLL", "600")),
            ai=int(os.environ.get("RATE_LIMIT_AI", "10")),
            read=int(os.environ.get("RATE_LIMIT_READ", "40")),
            voice=int(os.environ.get("RATE_LIMIT_VOICE", "20")),
        )


AI_WINDOW_S = 3600
# A solution still waiting for model-proposed methods after this long has lost them
# (the AI service is down or behind): say so, so the page stops waiting.
MORE_GIVE_UP_S = 120


def default_checks(client: redis.Redis, settings: Settings) -> dict[str, Check]:
    return {
        "postgres": postgres_check(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)),
        "redis": redis_check(client),
        "workers": workers_check(client),
        # Each of these is an AWS request: answer from a short cache.
        "queue": cached(queue_check(settings.queue_name), ttl_s=15),
        "jobs table": cached(table_check(settings.table_name), ttl_s=15),
    }


def reading_service(db: Database | None) -> Reading:
    from stepsolve_ai.budget import Budget  # noqa: PLC0415 - loaded on the first use
    from stepsolve_ai.reading import (  # noqa: PLC0415
        ReadingService,
        backup_from_env,
        reader_from_env,
    )

    budget = Budget.from_env(db) if db is not None else None
    return ReadingService(reader_from_env(), budget, backup_from_env())


def voice_minutes(db: Database | None) -> Minutes | None:
    from stepsolve_ai.minutes import VoiceMinutes  # noqa: PLC0415

    return VoiceMinutes.from_env(db) if db is not None else None


def default_transcriber() -> Any:
    from stepsolve_ai.transcribe import transcriber_from_env  # noqa: PLC0415

    return transcriber_from_env()


def answer_response(p: Progress) -> JSONResponse | dict[str, Any]:
    """A finished job as the HTTP answer, or 202 with where to ask again."""
    a = p.answer
    if a is None:
        if p.source == "lost":
            return JSONResponse(
                status_code=504,
                content={"error": "lost", "message": "No solver answered in time; try again."},
            )
        return JSONResponse(
            status_code=202,
            content={"job": p.job_id, "status": p.source, "poll": f"/api/jobs/{p.job_id}"},
        )
    if not a.ok or a.value is None:
        status, message = FAILURES.get(a.error or "", (500, "The solver failed on this problem."))
        return JSONResponse(status_code=status, content={"error": a.error, "message": message})
    body = {k: v for k, v in a.value.items() if k != "more_since"}
    since = a.value.get("more_since")
    if body.get("more") == "pending" and isinstance(since, (int, float)):
        body["more"] = "done" if time.time() - since > MORE_GIVE_UP_S else "pending"
    return {**body, "worker_ms": a.worker_ms, "cache": p.source, "job": p.job_id}


def create_app(
    checks: dict[str, Check] | None = None,
    jobs: Jobs | None = None,
    status_client: redis.Redis | None = None,
    origin_secret: str | None = None,
    limiter: RateLimiter | None = None,
    limits: Limits | None = None,
    reading: Reading | None = None,
    transcriber: Any = None,
    minutes: Minutes | None = None,
    events: Events | None = None,
) -> FastAPI:
    """With no arguments, the production app built from the environment. Tests pass
    their own checks and a fake ``jobs``; then nothing real is connected to."""
    production = jobs is None
    settings = Settings.from_env()
    client = status_client or (redis_client() if production else None)
    url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    db = Database(url) if production else None
    # Its own connection: a slow write of statistics must not hold up a solution.
    recorder = Recorder(Database(url)) if production and events is None else None
    usage: Events = events or recorder or NoEvents()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if db is not None:
            for attempt in range(15):
                try:
                    db.migrate()
                    break
                except Exception as exc:  # noqa: BLE001 - Postgres may still be starting
                    log.warning("migrations not applied yet (%s); retrying", exc)
                    time.sleep(min(2.0, 0.2 * (attempt + 1)))
        yield
        if recorder is not None:
            recorder.close()

    app = FastAPI(title="StepSolve API", version="0.1.0", lifespan=lifespan)
    # In production only CloudFront may call the API: it adds this header, and the
    # instance's firewall only admits CloudFront's addresses. Unset locally.
    secret = origin_secret if origin_secret is not None else os.environ.get("ORIGIN_SECRET", "")
    if secret:

        @app.middleware("http")
        async def require_origin_header(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            given = request.headers.get(ORIGIN_HEADER, "")
            if not hmac.compare_digest(given.encode(), secret.encode()):
                return JSONResponse(status_code=403, content={"error": "forbidden"})
            return await call_next(request)

    if checks is None:
        checks = default_checks(client or redis_client(), settings)
    app.state.checks = checks
    if jobs is None:
        assert client is not None
        redis_for_jobs = client
        jobs = LazyJobs(lambda: job_service(redis_for_jobs, db, settings))
    app.state.jobs = jobs
    app.state.status_client = client
    if limiter is None and client is not None:
        limiter = RateLimiter(client)
    rates = limits or Limits.from_env()
    ai_enabled = os.environ.get("AI", "on") != "off"

    def limited(
        request: Request, route: str, limit: int, window_s: int = WINDOW_S
    ) -> JSONResponse | None:
        if limiter is None:
            return None
        verdict = limiter.check(route, client_ip(request, bool(secret)), limit, window_s)
        if verdict.allowed:
            return None
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(verdict.retry_after_s)},
            content={"error": "rate_limited", "message": "Too many requests; wait a moment."},
        )

    def refused(status: int, error: str, message: str, retry_after: str) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            headers={"Retry-After": retry_after},
            content={"error": error, "message": message},
        )

    @app.get("/api/healthz")
    def healthz() -> dict[str, str]:
        """Liveness: the process is up. Never touches dependencies."""
        return {"status": "ok", "solver": solver_fingerprint()}

    @app.get("/api/readyz")
    def readyz(response: Response) -> dict[str, object]:
        """Readiness: every dependency answers. 503 if any does not."""
        results = run_checks(app.state.checks)
        ready = all(r.ok for r in results)
        if not ready:
            response.status_code = 503
        return {
            "status": "ready" if ready else "not_ready",
            "checks": {r.name: {"ok": r.ok, "detail": r.detail} for r in results},
        }

    @app.post("/api/solve", response_model=None)
    def solve(req: SolveRequest, request: Request) -> dict[str, Any] | JSONResponse:
        """Solve a typed problem: 200 with the solution if it is cached or finishes within
        a couple of seconds, else 202 with a job to poll. 400 (with the position) if it
        doesn't parse."""
        if (blocked := limited(request, "solve", rates.solve)) is not None:
            return blocked
        started = time.perf_counter()
        note: dict[str, Any] = {"outcome": "failed"}
        try:
            return find_answer(req, request, note)
        finally:
            usage.record("solve", ms=(time.perf_counter() - started) * 1000, **note)

    def find_answer(
        req: SolveRequest, request: Request, note: dict[str, Any]
    ) -> dict[str, Any] | JSONResponse:
        """``note`` collects what the usage statistics keep about it."""
        try:
            tree = parse(req.latex)
        except ParseError as err:
            note["outcome"] = "parse"
            return JSONResponse(
                status_code=400,
                content={
                    "error": "parse",
                    "message": err.message,
                    "position": err.position,
                    "length": err.length,
                },
            )
        job = Job(
            id=solution_key(tree),
            latex=req.latex,
            problem_hash=canonicalize(tree).hash,
            solver=solver_fingerprint(),
        )
        note["kind"] = classify(tree)
        ai = None
        if ai_enabled and note["kind"] in PROPOSAL_KINDS:
            ip = client_ip(request, bool(secret))

            def ai() -> bool:
                if limiter is None:
                    return True
                return limiter.check("ai", ip, rates.ai, window_s=AI_WINDOW_S).allowed

        try:
            progress = app.state.jobs.submit(job, ai)
        except Busy:
            note["outcome"] = "busy"
            return refused(503, "busy", "The solver is busy; try again shortly.", "2")
        except Unavailable:
            note["outcome"] = "unavailable"
            return refused(503, "unavailable", "The solver can't be reached right now.", "5")
        found = progress.answer
        if found is None:
            note["outcome"] = "queued"  # the worker's own event has how it went
        else:
            note["cache"] = progress.source
            solved = found.ok and found.value is not None and not found.value.get("error")
            note["outcome"] = "ok" if solved else (found.error or "failed")
        return answer_response(progress)

    @app.get("/api/jobs/{job_id}", response_model=None)
    def job_status(job_id: str, request: Request) -> dict[str, Any] | JSONResponse:
        """A job's answer once it has one; 202 while it is queued or running."""
        if not JOB_ID.match(job_id):
            return JSONResponse(status_code=404, content={"error": "not_found"})
        if (blocked := limited(request, "poll", rates.poll)) is not None:
            return blocked
        try:
            progress = app.state.jobs.status(job_id)
        except NotFound:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        except Unavailable:
            return refused(503, "unavailable", "The solver can't be reached right now.", "5")
        return answer_response(progress)

    def from_cloudfront(socket: WebSocket) -> bool:
        """The origin check again: HTTP middleware doesn't see WebSockets."""
        given = socket.headers.get(ORIGIN_HEADER, "")
        return not secret or hmac.compare_digest(given.encode(), secret.encode())

    def voice_within_rate(socket: WebSocket) -> bool:
        if limiter is None:
            return True
        ip = client_ip(socket, bool(secret))
        return limiter.check("voice", ip, rates.voice, window_s=3600).allowed

    reader = reading or LazyReading(lambda: reading_service(db))
    app.include_router(
        voice_routes(
            reader,
            lambda: transcriber or default_transcriber(),
            lambda: minutes or voice_minutes(db),
            from_cloudfront,
            voice_within_rate,
            usage,
        )
    )
    app.include_router(usage_routes(usage, limited))
    app.include_router(
        status_routes(
            Status(
                lambda: app.state.checks,
                lambda: app.state.jobs.waiting(),
                db.run if db is not None else None,
            ),
            limited,
        )
    )
    app.include_router(
        reading_routes(
            reader,
            Handoffs(client) if client is not None else None,
            limited,
            rates.read,
            usage,
            rates.voice,
        )
    )

    @app.get("/api/sandbox")
    def sandbox() -> dict[str, object]:
        """What each live worker's sandbox enforces, and its counters."""
        c = app.state.status_client or redis_client()
        out: dict[str, object] = {}
        for key in c.scan_iter(match=f"{SANDBOX_STATUS_PREFIX}*", count=100):
            raw = c.get(key)
            if raw:
                name = key.decode() if isinstance(key, bytes) else str(key)
                out[name.removeprefix(SANDBOX_STATUS_PREFIX)] = json.loads(raw)
        return {"solver": solver_fingerprint(), "workers": out}

    return app

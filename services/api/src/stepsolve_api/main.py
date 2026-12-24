"""FastAPI app: liveness, readiness, and solving (phase 3)."""

from __future__ import annotations

import hmac
import json
import os
from collections.abc import Awaitable, Callable

import redis
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from stepsolve_api.readiness import (
    Check,
    postgres_check,
    redis_check,
    run_checks,
    workers_check,
)
from stepsolve_api.solving import Busy, NoAnswer, RedisSolver, Solver
from stepsolve_core import ParseError, canonicalize, parse
from stepsolve_core.jobs import SANDBOX_STATUS_PREFIX
from stepsolve_core.lexer import MAX_INPUT_CHARS


def redis_client(socket_timeout: float | None = 2) -> redis.Redis:
    return redis.Redis.from_url(
        os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        socket_timeout=socket_timeout,
        socket_connect_timeout=2,
    )


class SolveRequest(BaseModel):
    latex: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)


# Sandbox outcomes -> (HTTP status, message for the student)
FAILURES = {
    "timeout": (422, "This problem took too long to solve."),
    "cpu_limit": (422, "This problem took too long to solve."),
    "memory_limit": (422, "This problem needs more memory than the solver allows."),
}


def default_checks() -> dict[str, Check]:
    client = redis_client()
    return {
        "postgres": postgres_check(
            os.environ.get(
                "DATABASE_URL", "postgresql://stepsolve:stepsolve@localhost:5432/stepsolve"
            )
        ),
        "redis": redis_check(client),
        "workers": workers_check(client),
    }


ORIGIN_HEADER = "x-origin-verify"


def create_app(
    checks: dict[str, Check] | None = None,
    solver: Solver | None = None,
    status_client: redis.Redis | None = None,
    origin_secret: str | None = None,
) -> FastAPI:
    app = FastAPI(title="StepSolve API", version="0.1.0")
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

    app.state.checks = checks if checks is not None else default_checks()
    # The solve call blocks on Redis for up to its own deadline: no socket timeout.
    app.state.solver = solver if solver is not None else RedisSolver(redis_client(None))
    app.state.status_client = status_client

    @app.get("/api/healthz")
    def healthz() -> dict[str, str]:
        """Liveness: the process is up. Never touches dependencies."""
        return {"status": "ok"}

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
    def solve(req: SolveRequest) -> dict[str, object] | JSONResponse:
        """Solve a typed problem. 400 with the error's position if it doesn't parse."""
        try:
            tree = parse(req.latex)
        except ParseError as err:
            return JSONResponse(
                status_code=400,
                content={
                    "error": "parse",
                    "message": err.message,
                    "position": err.position,
                    "length": err.length,
                },
            )
        canonical = canonicalize(tree)
        try:
            outcome = app.state.solver(req.latex)
        except Busy:
            return JSONResponse(
                status_code=503,
                headers={"Retry-After": "2"},
                content={"error": "busy", "message": "The solver is busy; try again shortly."},
            )
        except NoAnswer:
            return JSONResponse(
                status_code=504,
                content={"error": "timeout", "message": "No solver answered in time."},
            )
        if not outcome.ok or outcome.value is None:
            status, message = FAILURES.get(
                outcome.error or "", (500, "The solver failed on this problem.")
            )
            return JSONResponse(
                status_code=status, content={"error": outcome.error, "message": message}
            )
        return {
            **outcome.value,
            "hash": canonical.hash,
            "worker_ms": outcome.worker_ms,
        }

    @app.get("/api/sandbox")
    def sandbox() -> dict[str, object]:
        """What each live worker's sandbox enforces, and its counters."""
        client = app.state.status_client or redis_client()
        out: dict[str, object] = {}
        for key in client.scan_iter(match=f"{SANDBOX_STATUS_PREFIX}*", count=100):
            raw = client.get(key)
            if raw:
                name = key.decode() if isinstance(key, bytes) else str(key)
                out[name.removeprefix(SANDBOX_STATUS_PREFIX)] = json.loads(raw)
        return {"workers": out}

    return app

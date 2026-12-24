"""FastAPI app. Phase 1: liveness and readiness only."""

from __future__ import annotations

import os

import redis
from fastapi import FastAPI, Response

from stepsolve_api.readiness import (
    Check,
    postgres_check,
    redis_check,
    run_checks,
    workers_check,
)


def default_checks() -> dict[str, Check]:
    client = redis.Redis.from_url(
        os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        socket_timeout=2,
        socket_connect_timeout=2,
    )
    return {
        "postgres": postgres_check(
            os.environ.get(
                "DATABASE_URL", "postgresql://stepsolve:stepsolve@localhost:5432/stepsolve"
            )
        ),
        "redis": redis_check(client),
        "workers": workers_check(client),
    }


def create_app(checks: dict[str, Check] | None = None) -> FastAPI:
    app = FastAPI(title="StepSolve API", version="0.1.0")
    app.state.checks = checks if checks is not None else default_checks()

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

    return app

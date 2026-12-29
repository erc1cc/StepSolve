from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from stepsolve_api.main import ORIGIN_HEADER, create_app
from stepsolve_api.readiness import Check
from stepsolve_api.solving import Progress
from stepsolve_jobs.contract import Job

OK: dict[str, Check] = {"postgres": lambda: None}
SECRET = "test-only-secret"  # noqa: S105 - a fixture, not a credential


class Never:
    def submit(self, job: Job, ai: Any = None) -> Progress:
        raise AssertionError("the job service should not be reached")

    def status(self, job_id: str) -> Progress:
        raise AssertionError("the job service should not be reached")

    def waiting(self) -> int:
        raise AssertionError("the job service should not be reached")


def test_without_a_secret_everything_is_open() -> None:
    client = TestClient(create_app(OK, jobs=Never(), origin_secret=""))
    assert client.get("/api/healthz").status_code == 200


def test_with_a_secret_the_header_is_required() -> None:
    client = TestClient(create_app(OK, jobs=Never(), origin_secret=SECRET))
    assert client.get("/api/healthz").status_code == 403
    assert client.get("/api/healthz", headers={ORIGIN_HEADER: "wrong"}).status_code == 403
    assert client.get("/api/healthz", headers={ORIGIN_HEADER: SECRET}).status_code == 200
    resp = client.post("/api/solve", json={"latex": "x"})
    assert resp.status_code == 403 and resp.json() == {"error": "forbidden"}

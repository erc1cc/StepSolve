from fastapi.testclient import TestClient

from stepsolve_api.main import create_app


def ok() -> None:
    return None


def boom() -> None:
    raise ConnectionError("refused")


def test_healthz_never_touches_dependencies() -> None:
    client = TestClient(create_app({"postgres": boom}))
    resp = client.get("/api/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok" and len(body["solver"]) == 16


def test_readyz_all_ok() -> None:
    client = TestClient(create_app({"postgres": ok, "redis": ok, "workers": ok}))
    resp = client.get("/api/readyz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ready"


def test_readyz_reports_each_failure() -> None:
    client = TestClient(
        create_app({"postgres": boom, "redis": ok, "workers": lambda: "no live workers"})
    )
    resp = client.get("/api/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["postgres"] == {"ok": False, "detail": "ConnectionError: refused"}
    assert body["checks"]["redis"]["ok"] is True
    assert body["checks"]["workers"]["detail"] == "no live workers"

"""POST /api/read/image and the phone handoff."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from services.api.tests.test_solve import FakeJobs
from stepsolve_ai.images import BadImage
from stepsolve_ai.reading import Paused, ReadFailed
from stepsolve_api.handoff import MAX_PHOTOS, Expired, Handoffs
from stepsolve_api.main import Limits, create_app
from stepsolve_api.readiness import Check
from stepsolve_api.reading import MAX_IMAGE_BYTES

OK: dict[str, Check] = {"postgres": lambda: None}
PROBLEMS = [{"latex": "x+1", "ok": True}]


class MemoryRedis:
    """The few commands the handoff and the rate limiter use."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def set(self, key: str, value: Any, ex: int | None = None, keepttl: bool = False,
            xx: bool = False) -> None:  # fmt: skip
        if not xx or key in self.data:
            self.data[key] = value.encode() if isinstance(value, str) else value

    def get(self, key: str) -> Any:
        return self.data.get(key)

    def pipeline(self) -> MemoryRedis:
        self.results: list[Any] = []
        return self

    def incr(self, key: str) -> None:
        self.data[key] = self.data.get(key, 0) + 1
        self.results.append(self.data[key])

    def expire(self, key: str, seconds: int) -> None:
        self.results.append(True)

    def execute(self) -> list[Any]:
        return self.results


class FakeReading:
    def __init__(self, result: Any = PROBLEMS) -> None:
        self.result = result
        self.images: list[bytes] = []

    def image(self, data: bytes) -> list[dict[str, Any]]:
        self.images.append(data)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result  # type: ignore[no-any-return]

    def speech(self, heard: str) -> list[dict[str, Any]]:
        return self.image(heard.encode())


def client(reading: FakeReading, store: Any = None, **kw: Any) -> TestClient:
    app = create_app(OK, jobs=FakeJobs(), reading=reading, status_client=store, **kw)
    return TestClient(app)


def test_a_picture_comes_back_as_problems() -> None:
    reading = FakeReading()
    resp = client(reading).post("/api/read/image", content=b"picture")
    assert resp.status_code == 200 and resp.json() == {"problems": PROBLEMS}
    assert reading.images == [b"picture"]


@pytest.mark.parametrize(
    ("result", "status", "error"),
    [
        (BadImage("Too small."), 422, "bad_image"),
        ([], 422, "nothing_found"),
        (Paused(), 503, "paused"),
        (ReadFailed("slow"), 502, "read_failed"),
        (RuntimeError("bug"), 502, "read_failed"),
    ],
)
def test_failures_have_a_message_for_the_student(result: Any, status: int, error: str) -> None:
    resp = client(FakeReading(result)).post("/api/read/image", content=b"x")
    assert resp.status_code == status
    assert resp.json()["error"] == error and resp.json()["message"]
    assert "bug" not in resp.text and "slow" not in resp.text


def test_oversized_uploads_never_reach_the_reader() -> None:
    reading = FakeReading()
    c = client(reading)
    big = b"x" * (MAX_IMAGE_BYTES + 1)
    assert c.post("/api/read/image", content=big).status_code == 413

    def chunks() -> Any:  # no Content-Length to go by
        for _ in range(6):
            yield b"x" * (1024 * 1024)

    assert c.post("/api/read/image", content=chunks()).status_code == 413
    assert reading.images == []


def test_pictures_are_rate_limited_by_the_hour() -> None:
    c = client(FakeReading(), MemoryRedis(), limits=Limits(read=2))
    codes = [c.post("/api/read/image", content=b"x").status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_the_origin_check_covers_reading() -> None:
    c = client(FakeReading(), origin_secret="s3cret")  # noqa: S106
    assert c.post("/api/read/image", content=b"x").status_code == 403


def test_a_phone_hands_its_photo_to_the_desktop() -> None:
    store = MemoryRedis()
    reading = FakeReading()
    c = client(reading, store)
    made = c.post("/api/handoff").json()
    desktop, phone = f"/api/handoff/{made['id']}", f"/api/handoff/{made['code']}"
    assert c.get(desktop).json()["status"] == "waiting"
    assert c.post(f"{phone}/open").status_code == 200
    assert c.get(desktop).json()["status"] == "opened"

    sent = c.post(f"{phone}/photo", content=b"photo")
    assert sent.json() == {"status": "done", "count": 1}  # not what was read
    assert c.get(desktop).json() == {"status": "done", "photo": 1, "problems": PROBLEMS}
    # The photo itself is nowhere in Redis, and the phone's code can't read the result.
    assert not any(b"photo\x00" in v or v == b"photo" for v in store.data.values() if v != 1
                   and isinstance(v, bytes))  # fmt: skip
    assert c.get(phone).status_code == 404

    # A second try replaces the first, and a failure says so on both.
    reading.result = []
    assert c.post(f"{phone}/photo", content=b"blurry").status_code == 422
    after = c.get(desktop).json()
    assert (after["status"], after["photo"], after["error"]) == ("failed", 2, "nothing_found")


def test_unknown_codes_are_refused_before_reading() -> None:
    reading = FakeReading()
    c = client(reading, MemoryRedis())
    for code in ("A" * 22, "short", "bad*code" * 4):
        assert c.post(f"/api/handoff/{code}/photo", content=b"x").status_code == 404
        assert c.get(f"/api/handoff/{code}").status_code == 404
    assert reading.images == []


def test_a_late_answer_does_not_replace_a_newer_photo() -> None:
    h = Handoffs(MemoryRedis())
    made = h.start()
    first, second = h.reading(made["code"]), h.reading(made["code"])
    h.finish(made["code"], second, {"status": "done", "problems": ["new"]})
    h.finish(made["code"], first, {"status": "done", "problems": ["old"]})
    assert h.status(made["id"])["problems"] == ["new"]


def test_a_code_takes_a_limited_number_of_photos() -> None:
    h = Handoffs(MemoryRedis())
    code = h.start()["code"]
    for _ in range(MAX_PHOTOS):
        h.reading(code)
    with pytest.raises(Expired):
        h.reading(code)

"""The microphone's WebSocket, with a fake Transcribe."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from services.api.tests.test_read_routes import OK, PROBLEMS, FakeReading, MemoryRedis
from services.api.tests.test_solve import FakeJobs
from stepsolve_ai.reading import Paused
from stepsolve_ai.transcribe import FakeTranscriber, OnPartial, TranscribeError
from stepsolve_api import voice
from stepsolve_api.main import Limits, create_app
from stepsolve_api.voice import BYTES_PER_SECOND, MAX_SECONDS

SECOND = b"\x01" * BYTES_PER_SECOND


class FakeMinutes:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.recorded: list[float] = []

    def allows(self, seconds: float) -> bool:
        return self.allowed

    def record(self, seconds: float) -> None:
        self.recorded.append(seconds)


def app(reading: Any = None, **kw: Any) -> TestClient:
    kw.setdefault("transcriber", FakeTranscriber("x plus one"))
    kw.setdefault("minutes", FakeMinutes())
    store = kw.pop("store", None)
    return TestClient(
        create_app(OK, jobs=FakeJobs(), reading=reading or FakeReading(), status_client=store, **kw)
    )


def say(client: TestClient, *messages: bytes | str, headers: Any = None) -> list[dict[str, Any]]:
    """Send a recording; every reply, in order."""
    got: list[dict[str, Any]] = []
    with client.websocket_connect("/api/read/voice", headers=headers or {}) as ws:
        got.append(ws.receive_json())
        if got[0]["type"] != "ready":
            return got
        for m in messages:
            ws.send_text(m) if isinstance(m, str) else ws.send_bytes(m)
        while got[-1]["type"] not in ("done", "error"):
            got.append(ws.receive_json())
    return got


@pytest.mark.parametrize("setting", ["off", "Transcribe"])
def test_voice_off_or_misspelt_never_makes_up_words(
    setting: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOICE", setting)
    assert [m["error"] for m in say(app(transcriber=None), SECOND, "stop")] == ["unavailable"]


def test_speech_comes_back_as_words_then_problems() -> None:
    reading, minutes = FakeReading(), FakeMinutes()
    got = say(app(reading, minutes=minutes), SECOND, SECOND, "stop")
    assert [m["type"] for m in got] == ["ready", "partial", "partial", "partial", "done"]
    assert got[1]["heard"] == "x"
    assert got[-1] == {"type": "done", "heard": "x plus one", "problems": PROBLEMS}
    assert reading.images == [b"x plus one"] and minutes.recorded == [2.0]


def test_audio_past_thirty_seconds_is_not_sent_on() -> None:
    fake, minutes = FakeTranscriber("x"), FakeMinutes()
    got = say(app(transcriber=fake, minutes=minutes), *[SECOND] * (MAX_SECONDS + 3))
    assert got[-1]["type"] == "done"  # no "stop" needed: the limit ends it
    assert fake.bytes_heard == MAX_SECONDS * BYTES_PER_SECOND
    assert minutes.recorded == [MAX_SECONDS]


def test_cancelling_reads_nothing_but_still_counts_the_audio() -> None:
    reading, minutes = FakeReading(), FakeMinutes()
    client = app(reading, minutes=minutes)
    with client.websocket_connect("/api/read/voice") as ws:
        ws.receive_json()
        ws.send_bytes(SECOND)
        ws.send_text("cancel")
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_json()
    assert reading.images == [] and minutes.recorded == [1.0]


class Broken:
    async def transcribe(self, audio: AsyncIterator[bytes], on_partial: OnPartial) -> str:
        raise TranscribeError("AccessDenied: arn:aws:secret")


@pytest.mark.parametrize(
    ("kw", "error"),
    [
        ({"transcriber": Broken()}, "voice_failed"),
        ({"transcriber": FakeTranscriber("")}, "nothing_heard"),
        ({"minutes": FakeMinutes(allowed=False)}, "paused"),
        ({"reading": FakeReading([])}, "nothing_found"),
        ({"reading": FakeReading(Paused())}, "paused"),
    ],
)
def test_failures_have_a_message_for_the_student(kw: Any, error: str) -> None:
    last = say(app(**kw), SECOND, "stop")[-1]
    assert last["type"] == "error" and last["error"] == error and last["message"]
    assert "arn" not in last["message"]


def test_recordings_are_rate_limited() -> None:
    client = app(store=MemoryRedis(), limits=Limits(voice=1))
    assert say(client, SECOND, "stop")[-1]["type"] == "done"
    assert say(client, SECOND, "stop")[-1]["error"] == "rate_limited"


def test_only_a_few_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voice, "AT_ONCE", 1)
    client = app()
    with client.websocket_connect("/api/read/voice") as first:
        first.receive_json()
        assert say(client, SECOND, "stop")[-1]["error"] == "busy"
        first.send_bytes(SECOND)
        first.send_text("stop")
        while first.receive_json()["type"] != "done":
            pass
    assert say(client, SECOND, "stop")[-1]["type"] == "done"  # the place is free again


def test_only_cloudfront_may_connect() -> None:
    client = app(origin_secret="s3cret")  # noqa: S106
    with pytest.raises(WebSocketDisconnect):
        say(client, SECOND, "stop")
    got = say(client, SECOND, "stop", headers={"x-origin-verify": "s3cret"})
    assert got[-1]["type"] == "done"


# --- /api/read/speech: the words, from a browser that recognizes speech itself


def test_words_from_the_browser_become_problems() -> None:
    reading = FakeReading()
    resp = app(reading).post("/api/read/speech", json={"heard": "x plus one"})
    assert resp.status_code == 200 and resp.json() == {"problems": PROBLEMS}
    assert reading.images == [b"x plus one"]


@pytest.mark.parametrize(
    ("found", "status", "error"), [([], 422, "nothing_found"), (Paused(), 503, "paused")]
)
def test_words_that_cannot_be_read(found: Any, status: int, error: str) -> None:
    resp = app(FakeReading(found)).post("/api/read/speech", json={"heard": "hello there"})
    assert resp.status_code == status and resp.json()["error"] == error
    if error == "nothing_found":
        assert "didn't sound like" in resp.json()["message"]


@pytest.mark.parametrize("body", [{}, {"heard": ""}, {"heard": "x" * 1001}])
def test_no_words_or_too_many(body: Any) -> None:
    assert app().post("/api/read/speech", json=body).status_code == 422


def test_words_and_recordings_share_one_limit() -> None:
    client = app(store=MemoryRedis(), limits=Limits(voice=1))
    assert client.post("/api/read/speech", json={"heard": "x"}).status_code == 200
    assert client.post("/api/read/speech", json={"heard": "x"}).status_code == 429
    assert say(client, SECOND, "stop")[-1]["error"] == "rate_limited"

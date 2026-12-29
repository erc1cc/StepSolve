"""The Transcribe stream: framing, transcripts, signing, and the monthly minutes."""

from __future__ import annotations

import asyncio
import json
import os
import struct
import zlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from botocore.credentials import Credentials
from botocore.eventstream import EventStreamBuffer

from stepsolve_ai.minutes import VoiceMinutes
from stepsolve_ai.transcribe import (
    CHUNK_BYTES,
    AwsTranscriber,
    FakeTranscriber,
    TranscribeError,
    audio_event,
    even_chunks,
    relay,
    transcriber_from_env,
)
from stepsolve_jobs.db import Database


async def pieces(*sizes: int) -> AsyncIterator[bytes]:
    for n in sizes:
        yield b"\x01" * n


async def nothing(heard: str) -> None:
    pass


def decode(frame: bytes) -> Any:
    buffer = EventStreamBuffer()
    buffer.add_data(frame)
    (event,) = list(buffer)
    return event


def test_the_voice_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOICE", "off")
    assert transcriber_from_env() is None
    monkeypatch.setenv("VOICE", "transcribe")
    assert isinstance(transcriber_from_env(), AwsTranscriber)
    monkeypatch.setenv("VOICE", "Transcribe")
    with pytest.raises(ValueError, match="VOICE must be"):
        transcriber_from_env()


def server_event(payload: dict[str, Any], message_type: str = "event", **headers: str) -> bytes:
    raw = b""
    for name, value in ({"message_type": message_type} | headers).items():
        n, v = f":{name.replace('_', '-')}".encode(), value.encode()
        raw += struct.pack("!B", len(n)) + n + struct.pack("!BH", 7, len(v)) + v
    body = json.dumps(payload).encode()
    prelude = struct.pack("!II", 16 + len(raw) + len(body), len(raw))
    prelude += struct.pack("!I", zlib.crc32(prelude))
    return prelude + raw + body + struct.pack("!I", zlib.crc32(prelude + raw + body))


def result(text: str, partial: bool) -> bytes:
    alternatives = [{"Transcript": text}]
    return server_event(
        {"Transcript": {"Results": [{"IsPartial": partial, "Alternatives": alternatives}]}}
    )


class FakeSocket:
    """Transcribe's end: answers once the empty, closing audio event has arrived."""

    def __init__(self, replies: list[bytes]) -> None:
        self.replies = replies
        self.sent: list[bytes] = []
        self.ended = asyncio.Event()

    async def send(self, frame: bytes) -> None:
        event = decode(frame)
        assert event.headers[":event-type"] == "AudioEvent"
        self.sent.append(event.payload)
        if not event.payload:
            self.ended.set()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        await asyncio.wait_for(self.ended.wait(), 2)
        for reply in self.replies:
            yield reply


def test_aws_own_decoder_reads_our_frames() -> None:
    event = decode(audio_event(b"\x00\x01" * 1600))
    assert event.payload == b"\x00\x01" * 1600
    assert event.headers[":message-type"] == "event"
    assert decode(audio_event(b"")).payload == b""


def test_audio_is_rechunked_evenly_and_never_splits_a_sample() -> None:
    async def sizes() -> list[int]:
        return [len(c) async for c in even_chunks(pieces(1000, 5000, 1, 502))]

    assert asyncio.run(sizes()) == [CHUNK_BYTES, CHUNK_BYTES, 102]


def test_the_transcript_grows_and_settles() -> None:
    socket_replies = [
        result("the integral", True),
        result("the integral of", True),
        result("The integral of x squared.", False),
        result("dx", True),
        result("DX.", False),
    ]
    seen: list[str] = []

    async def go() -> str:
        async def partial(heard: str) -> None:
            seen.append(heard)

        socket = FakeSocket(socket_replies)
        heard = await relay(socket, pieces(CHUNK_BYTES, 10), partial)
        assert [len(p) for p in socket.sent] == [CHUNK_BYTES, 10, 0]
        return heard

    assert asyncio.run(go()) == "The integral of x squared. DX."
    assert seen[0] == "the integral" and seen[-1] == "The integral of x squared. DX."


def test_a_refusal_from_transcribe_is_an_error() -> None:
    refused = server_event(
        {"Message": "bad audio"}, message_type="exception", exception_type="BadRequestException"
    )
    with pytest.raises(TranscribeError, match="BadRequestException: bad audio"):
        asyncio.run(relay(FakeSocket([refused]), pieces(10), nothing))


def test_a_microphone_that_goes_away_stops_the_stream() -> None:
    class Gone(Exception):
        pass

    async def broken() -> AsyncIterator[bytes]:
        yield b"\x01" * CHUNK_BYTES
        raise Gone

    class Closing(FakeSocket):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            await asyncio.sleep(0.05)
            return
            yield b""

    with pytest.raises(Gone):
        asyncio.run(relay(Closing([]), broken(), nothing))


def test_the_url_is_signed_and_short_lived() -> None:
    url = AwsTranscriber("us-east-2").signed_url(Credentials("AKIDEXAMPLE", "secret", "token"))
    parts = urlparse(url)
    q = parse_qs(parts.query)
    assert parts.scheme == "wss" and parts.netloc.endswith("us-east-2.amazonaws.com:8443")
    assert q["sample-rate"] == ["16000"] and q["media-encoding"] == ["pcm"]
    assert q["X-Amz-Expires"] == ["60"] and q["X-Amz-Signature"]
    assert "/us-east-2/transcribe/aws4_request" in q["X-Amz-Credential"][0]
    assert "secret" not in url


def test_the_fake_follows_along() -> None:
    seen: list[str] = []

    async def go() -> str:
        async def partial(heard: str) -> None:
            seen.append(heard)

        return await FakeTranscriber("a b c").transcribe(pieces(*[CHUNK_BYTES] * 6), partial)

    assert asyncio.run(go()) == "a b c" and seen == ["a", "a b"]
    assert asyncio.run(FakeTranscriber().transcribe(pieces(), nothing)) == ""


def test_voice_minutes_stop_at_the_cap_and_reset_each_month() -> None:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    db = Database(url)
    db.migrate()
    db.run("DELETE FROM voice_usage WHERE month IN ('2031-05', '2031-06')")
    now = [datetime(2031, 5, 3, tzinfo=UTC)]
    minutes = VoiceMinutes(db, 1, clock=lambda: now[0])
    assert minutes.allows(30)
    minutes.record(25)
    minutes.record(10)
    assert not minutes.allows(30) and minutes.allows(25)
    now[0] = datetime(2031, 6, 1, tzinfo=UTC)
    assert minutes.allows(30)

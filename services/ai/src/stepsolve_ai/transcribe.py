"""Speech to words with Amazon Transcribe, while the student is still talking (phase 8).

Transcribe's streaming API over a WebSocket: a signed URL, then audio going out and
transcripts coming back as binary "event stream" messages. boto3 has no streaming
Transcribe, and AWS's separate Python package for it is a preview, so this frames the
one message it sends itself and leaves signing and decoding to botocore.

Audio is 16 kHz, mono, signed 16-bit little-endian. It passes through memory only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import struct
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol
from urllib.parse import urlencode

log = logging.getLogger("stepsolve.voice")

SAMPLE_RATE = 16_000
BYTES_PER_SECOND = SAMPLE_RATE * 2
CHUNK_BYTES = BYTES_PER_SECOND // 10  # 100 ms; Transcribe asks for even chunks of 50 to 200 ms

OnPartial = Callable[[str], Awaitable[None]]


class TranscribeError(Exception):
    """Transcribe couldn't be reached, or refused the audio."""


class Transcriber(Protocol):
    async def transcribe(self, audio: AsyncIterator[bytes], on_partial: OnPartial) -> str: ...


async def even_chunks(audio: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """The same audio in chunks of CHUNK_BYTES; the last may be shorter, never half a sample."""
    held = bytearray()
    async for piece in audio:
        held += piece
        while len(held) >= CHUNK_BYTES:
            yield bytes(held[:CHUNK_BYTES])
            del held[:CHUNK_BYTES]
    if tail := bytes(held[: len(held) // 2 * 2]):
        yield tail


def audio_event(chunk: bytes) -> bytes:
    """One AudioEvent in AWS's event-stream framing. An empty one ends the stream."""
    headers = b""
    for name, value in (
        (b":content-type", b"application/octet-stream"),
        (b":event-type", b"AudioEvent"),
        (b":message-type", b"event"),
    ):
        # Header value type 7 is a string with a two-byte length.
        headers += struct.pack("!B", len(name)) + name + struct.pack("!BH", 7, len(value)) + value
    prelude = struct.pack("!II", 16 + len(headers) + len(chunk), len(headers))
    prelude += struct.pack("!I", zlib.crc32(prelude))
    body = prelude + headers + chunk
    return body + struct.pack("!I", zlib.crc32(body))


class Transcript:
    """What has been heard so far: finished segments, then the one still changing."""

    def __init__(self) -> None:
        self.final: list[str] = []
        self.partial = ""

    def add(self, payload: dict[str, Any]) -> None:
        for result in payload.get("Transcript", {}).get("Results", []):
            options = result.get("Alternatives") or [{}]
            text = str(options[0].get("Transcript", "")).strip()
            if result.get("IsPartial"):
                self.partial = text
            else:
                self.partial = ""
                if text:
                    self.final.append(text)

    @property
    def text(self) -> str:
        return " ".join([*self.final, self.partial]).strip()


class AwsTranscriber:
    def __init__(self, region: str) -> None:
        self.region = region

    def signed_url(self, credentials: Any = None) -> str:
        """Good for one connection within a minute. Looking up credentials can block."""
        import boto3  # noqa: PLC0415 - production only
        from botocore.auth import SigV4QueryAuth  # noqa: PLC0415
        from botocore.awsrequest import AWSRequest  # noqa: PLC0415

        found = credentials or boto3.Session().get_credentials()
        if found is None:
            raise TranscribeError("no AWS credentials")
        query = urlencode(
            {"language-code": "en-US", "media-encoding": "pcm", "sample-rate": SAMPLE_RATE}
        )
        host = f"transcribestreaming.{self.region}.amazonaws.com:8443"
        request = AWSRequest("GET", f"https://{host}/stream-transcription-websocket?{query}")
        SigV4QueryAuth(
            found.get_frozen_credentials(), "transcribe", self.region, expires=60
        ).add_auth(request)
        return str(request.url).replace("https://", "wss://", 1)

    async def transcribe(self, audio: AsyncIterator[bytes], on_partial: OnPartial) -> str:
        from websockets.asyncio.client import connect  # noqa: PLC0415
        from websockets.exceptions import WebSocketException  # noqa: PLC0415

        try:
            url = await asyncio.to_thread(self.signed_url)
            async with connect(url, open_timeout=8, close_timeout=2) as ws:
                return await relay(ws, audio, on_partial)
        except TranscribeError:
            raise
        except (OSError, TimeoutError, WebSocketException) as exc:
            raise TranscribeError(f"{type(exc).__name__}: {exc}") from exc
        except Exception as exc:  # signing and credential errors come in many types
            raise TranscribeError(f"{type(exc).__name__}: {exc}") from exc


async def relay(ws: Any, audio: AsyncIterator[bytes], on_partial: OnPartial) -> str:
    """Send the audio and collect the transcript until Transcribe closes the connection."""
    from botocore.eventstream import EventStreamBuffer  # noqa: PLC0415

    async def send() -> None:
        async for chunk in even_chunks(audio):
            await ws.send(audio_event(chunk))
        await ws.send(audio_event(b""))

    heard = Transcript()
    sender = asyncio.create_task(send())
    try:
        async for message in ws:
            buffer = EventStreamBuffer()
            buffer.add_data(message)
            for event in buffer:
                payload = json.loads(event.payload or b"{}")
                if event.headers.get(":message-type") == "exception":
                    kind = event.headers.get(":exception-type")
                    raise TranscribeError(f"{kind}: {payload.get('Message')}")
                before = heard.text
                heard.add(payload)
                if heard.text != before:
                    await on_partial(heard.text)
        if sender.done():
            sender.result()  # a failure while sending is a failure
        return heard.text
    finally:
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)


class FakeTranscriber:
    """The local stack's Transcribe: hears the same words in every recording."""

    def __init__(self, words: str = "the integral of x times e to the x d x") -> None:
        self.words = words
        self.bytes_heard = 0

    async def transcribe(self, audio: AsyncIterator[bytes], on_partial: OnPartial) -> str:
        words = self.words.split()
        said = 0
        async for chunk in even_chunks(audio):
            self.bytes_heard += len(chunk)
            # A word every 300 ms of audio, as if following along.
            now = min(len(words), self.bytes_heard // (3 * CHUNK_BYTES))
            if now > said:
                said = now
                await on_partial(" ".join(words[:said]))
        return self.words if self.bytes_heard else ""


def transcriber_from_env() -> Transcriber | None:
    """None: voice is turned off."""
    mode = os.environ.get("VOICE", "fake")
    if mode == "off":
        return None
    if mode == "fake":
        return FakeTranscriber()
    if mode != "transcribe":  # never fall back to made-up words on a typo
        raise ValueError(f"VOICE must be transcribe, fake or off, not {mode!r}")
    return AwsTranscriber(os.environ.get("AWS_DEFAULT_REGION", "us-east-2"))

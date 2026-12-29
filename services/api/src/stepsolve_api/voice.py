"""Saying a problem: a WebSocket the page streams its microphone to (phase 8).

Since phase 11 only browsers without speech recognition of their own use this; the others
send the words to /api/read/speech.

    page ── 16 kHz audio, then "stop" ──> here ──> Transcribe
    page <── {"type": "partial", "heard"} ──────── as it is heard
    page <── {"type": "done", "heard", "problems"} once the words are read as math
         or  {"type": "error", "error", "message"}

The limits are enforced here, not in the page: 30 seconds of audio, a wall clock, a few
recordings at once, recordings per visitor per hour, and minutes per month.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from stepsolve_api.reading import NOT_MATH, Reading, Usage, note_reading, outcome

log = logging.getLogger("stepsolve.api")

BYTES_PER_SECOND = 32_000  # 16 kHz, 16-bit, mono
MAX_SECONDS = 30
WALL_CLOCK_S = 45  # opening the microphone, talking, and the last words coming back
IDLE_S = 8  # a page that stops sending audio has gone away
AT_ONCE = 4
NO_VOICE = "Voice needs Chrome, Edge or Safari. In this browser, type the problem instead."


class Minutes(Protocol):
    def allows(self, seconds: float) -> bool: ...

    def record(self, seconds: float) -> None: ...


class Cancelled(Exception):
    """The student cancelled, or the page went away."""


class Microphone:
    """The audio arriving on the socket, up to the limit."""

    def __init__(self, socket: WebSocket) -> None:
        self.socket = socket
        self.received = 0

    @property
    def seconds(self) -> float:
        return self.received / BYTES_PER_SECOND

    async def __aiter__(self) -> AsyncIterator[bytes]:
        limit = MAX_SECONDS * BYTES_PER_SECOND
        while self.received < limit:
            try:
                message = await asyncio.wait_for(self.socket.receive(), IDLE_S)
            except TimeoutError as exc:
                raise Cancelled from exc
            if message["type"] == "websocket.disconnect" or message.get("text") == "cancel":
                raise Cancelled
            if message.get("text") == "stop":
                return
            if data := message.get("bytes"):
                data = data[: limit - self.received]
                self.received += len(data)
                yield data


def failure(error: str, message: str) -> dict[str, Any]:
    return {"type": "error", "error": error, "message": message}


def voice_routes(
    reading: Reading,
    transcriber: Callable[[], Any],
    minutes: Callable[[], Minutes | None],
    allowed: Callable[[WebSocket], bool],
    within_rate: Callable[[WebSocket], bool],
    usage: Usage,
) -> APIRouter:
    router = APIRouter()
    active = 0

    async def listen(socket: WebSocket) -> dict[str, Any]:
        from stepsolve_ai.transcribe import TranscribeError  # noqa: PLC0415

        try:
            hear = transcriber()
        except ValueError:
            log.exception("voice is set up wrongly")
            hear = None
        if hear is None:
            return failure("unavailable", NO_VOICE)
        if not await run_in_threadpool(within_rate, socket):
            return failure("rate_limited", "Too many recordings for now; try again later.")
        meter = minutes()
        if meter is not None:
            try:
                fits = await run_in_threadpool(meter.allows, MAX_SECONDS)
            except Exception:  # can't tell what was used: don't use more
                log.exception("could not read the month's voice minutes")
                return failure("unavailable", "Voice isn't available right now. Try typing it.")
            if not fits:
                return failure(
                    "paused", "Voice is paused until next month. You can still type the problem."
                )

        async def partial(heard: str) -> None:
            await socket.send_json({"type": "partial", "heard": heard})

        mic = Microphone(socket)
        try:
            await socket.send_json({"type": "ready"})
            async with asyncio.timeout(WALL_CLOCK_S):
                heard = await hear.transcribe(aiter(mic), partial)
        except (TranscribeError, TimeoutError) as exc:
            log.warning("transcription failed: %s", exc)
            return failure("voice_failed", "That recording didn't go through. Try again.")
        finally:
            if meter is not None and mic.received:
                try:
                    await run_in_threadpool(meter.record, mic.seconds)
                except Exception:
                    log.exception("could not record the voice minutes")
        if not heard:
            return failure("nothing_heard", "Didn't catch that. Check your microphone, then retry.")
        status, body = await run_in_threadpool(outcome, lambda: reading.speech(heard))
        if status == 200:
            return {"type": "done", "heard": heard, **body}
        if body["error"] == "nothing_found":
            body = {**body, "message": NOT_MATH}
        return {"type": "error", "heard": heard, **body}

    @router.websocket("/api/read/voice")
    async def voice(socket: WebSocket) -> None:
        nonlocal active
        if not allowed(socket):
            await socket.close(code=1008)  # before accepting: the browser sees a 403
            return
        await socket.accept()
        started = time.perf_counter()
        try:
            if active >= AT_ONCE:
                result = failure("busy", "Too many people are talking at once; try again shortly.")
            else:
                active += 1
                try:
                    result = await listen(socket)
                finally:
                    active -= 1
            note_reading(usage, "voice", result, started)  # its time includes the talking
            await socket.send_json(result)
            await socket.close()
        except (Cancelled, WebSocketDisconnect, RuntimeError):
            # RuntimeError: sending on a socket the page has just closed.
            log.info("a recording was cancelled")
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await socket.close()

    return router

"""The routes that read a problem from a picture, straight or by way of a phone (phase 8)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import redis
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from stepsolve_api.handoff import Expired, Handoffs

log = logging.getLogger("stepsolve.api")

MAX_IMAGE_BYTES = 5 * 1024 * 1024

Limited = Callable[[Request, str, int, int], JSONResponse | None]


class Heard(BaseModel):
    """What the browser's own speech recognition made of it (phase 11)."""

    heard: str = Field(min_length=1, max_length=1000)


class Reading(Protocol):
    def image(self, data: bytes) -> list[dict[str, Any]]: ...

    def speech(self, heard: str) -> list[dict[str, Any]]: ...


class LazyReading:
    """Built on the first picture: the model's SDK is most of the memory this needs."""

    def __init__(self, build: Callable[[], Reading]) -> None:
        self._build = build
        self._made: Reading | None = None
        self._lock = threading.Lock()

    def _get(self) -> Reading:
        with self._lock:
            if self._made is None:
                self._made = self._build()
            return self._made

    def image(self, data: bytes) -> list[dict[str, Any]]:
        return self._get().image(data)

    def speech(self, heard: str) -> list[dict[str, Any]]:
        return self._get().speech(heard)


NOT_MATH = "That didn't sound like a math problem. Try again."
TOO_LARGE = "That picture is over 5 MB. Try a smaller one, or a screenshot."


async def body_up_to(request: Request, limit: int) -> bytes | None:
    """The request's body, or None once it passes ``limit``, without reading the rest."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            return None
    return bytes(data)


class Usage(Protocol):
    def record(self, name: str, visit: str | None = None, **data: Any) -> None: ...


def note_reading(usage: Usage, way: str, body: dict[str, Any], started: float) -> None:
    """For the statistics: how a reading went, not what was in it."""
    usage.record(
        "read",
        input=way,
        outcome=body.get("error", "ok"),
        count=len(body.get("problems", [])),
        ms=(time.perf_counter() - started) * 1000,
    )


def outcome(read: Callable[[], list[dict[str, Any]]]) -> tuple[int, dict[str, Any]]:
    """Run a reader and put whatever happens as (HTTP status, body)."""
    from stepsolve_ai.images import BadImage  # noqa: PLC0415 - loads the image libraries
    from stepsolve_ai.reading import Paused, ReadFailed  # noqa: PLC0415

    try:
        problems = read()
    except BadImage as exc:
        return 422, {"error": "bad_image", "message": str(exc)}
    except Paused:
        return 503, {
            "error": "paused",
            "message": "Reading pictures and speech is paused until next month. "
            "You can still type the problem.",
        }
    except ReadFailed:
        return 502, {
            "error": "read_failed",
            "message": "That couldn't be read just now. Try again.",
        }
    except Exception:
        log.exception("reading failed")
        return 502, {
            "error": "read_failed",
            "message": "That couldn't be read just now. Try again.",
        }
    if not problems:
        return 422, {
            "error": "nothing_found",
            "message": "No math problem found there. Try getting closer, with more light.",
        }
    return 200, {"problems": problems}


def reading_routes(
    reading: Reading,
    handoffs: Handoffs | None,
    limited: Limited,
    per_hour: int,
    usage: Usage,
    speech_per_hour: int = 20,
) -> APIRouter:
    router = APIRouter()

    def gone() -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"error": "expired", "message": "This link has expired. Make a new code."},
        )

    def down() -> JSONResponse:
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "5"},
            content={"error": "unavailable", "message": "That can't be done right now. Try again."},
        )

    @router.post("/api/read/image", response_model=None)
    async def read_image(request: Request) -> JSONResponse:
        """The picture is the request's body. 200 with the problems found in it."""
        blocked = await run_in_threadpool(limited, request, "read", per_hour, 3600)
        if blocked is not None:
            return blocked
        data = await body_up_to(request, MAX_IMAGE_BYTES)
        if data is None:
            return JSONResponse(
                status_code=413, content={"error": "too_large", "message": TOO_LARGE}
            )
        started = time.perf_counter()
        status, body = await run_in_threadpool(outcome, lambda: reading.image(data))
        note_reading(usage, "picture", body, started)
        return JSONResponse(status_code=status, content=body)

    @router.post("/api/read/speech", response_model=None)
    def read_speech(req: Heard, request: Request) -> JSONResponse:
        """Words to math. 200 with the problems found in them."""
        if (blocked := limited(request, "voice", speech_per_hour, 3600)) is not None:
            return blocked
        started = time.perf_counter()
        status, body = outcome(lambda: reading.speech(req.heard))
        if body.get("error") == "nothing_found":
            body = {**body, "message": NOT_MATH}
        note_reading(usage, "voice", body, started)
        return JSONResponse(status_code=status, content=body)

    if handoffs is None:
        return router

    @router.post("/api/handoff", response_model=None)
    def start(request: Request) -> dict[str, Any] | JSONResponse:
        if (blocked := limited(request, "handoff", 20, 3600)) is not None:
            return blocked
        try:
            return handoffs.start()
        except redis.RedisError:
            return down()

    @router.get("/api/handoff/{desktop}", response_model=None)
    def status(desktop: str, request: Request) -> dict[str, Any] | JSONResponse:
        if (blocked := limited(request, "poll", 600, 60)) is not None:
            return blocked
        try:
            return handoffs.status(desktop)
        except Expired:
            return gone()
        except redis.RedisError:
            return down()

    @router.post("/api/handoff/{code}/open", response_model=None)
    def opened(code: str, request: Request) -> dict[str, Any] | JSONResponse:
        if (blocked := limited(request, "poll", 600, 60)) is not None:
            return blocked
        try:
            handoffs.opened(code)
        except Expired:
            return gone()
        except redis.RedisError:
            return down()
        return {"status": "opened"}

    @router.post("/api/handoff/{code}/photo", response_model=None)
    async def photo(code: str, request: Request) -> JSONResponse:
        blocked = await run_in_threadpool(limited, request, "read", per_hour, 3600)
        if blocked is not None:
            return blocked
        try:
            # The code is checked before the picture is taken in.
            number = await run_in_threadpool(handoffs.reading, code)
        except Expired:
            return gone()
        except redis.RedisError:
            return down()
        code_status, body = 413, {"error": "too_large", "message": TOO_LARGE}
        started = time.perf_counter()
        try:
            data = await body_up_to(request, MAX_IMAGE_BYTES)
            if data is not None:
                started = time.perf_counter()  # not the upload: phones are slow at it
                code_status, body = await run_in_threadpool(outcome, lambda: reading.image(data))
        except Exception:  # the phone went away mid-upload
            log.info("a phone's upload was cut off")
            code_status, body = 400, {"error": "cut_off", "message": "The photo didn't arrive."}
        note_reading(usage, "phone", body, started)
        result = {"status": "done" if code_status == 200 else "failed", **body}
        try:
            await run_in_threadpool(handoffs.finish, code, number, result)
        except Expired:
            return gone()
        except redis.RedisError:
            return down()
        # The phone learns that it worked, not what was read.
        if code_status == 200:
            return JSONResponse({"status": "done", "count": len(body["problems"])})
        return JSONResponse(status_code=code_status, content=body)

    return router

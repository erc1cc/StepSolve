"""POST /api/events: what the page reports about its own use (phase 9).

Anonymous: a batch carries a random id that the page makes up when it loads and forgets when
it closes. Only the events and values in stepsolve_jobs.events can be stored.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Protocol

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from stepsolve_api.reading import Limited, body_up_to
from stepsolve_jobs.events import PAGE_EVENTS, clean

MAX_BYTES = 8 * 1024
MAX_EVENTS = 20
PER_MINUTE = 60


class Events(Protocol):
    def record(self, name: str, visit: str | None = None, **data: Any) -> None: ...


class NoEvents:
    def record(self, name: str, visit: str | None = None, **data: Any) -> None:
        pass


def usage_routes(events: Events, limited: Limited) -> APIRouter:
    router = APIRouter()

    @router.post("/api/events", response_model=None)
    async def report(request: Request) -> Response:
        blocked = await run_in_threadpool(limited, request, "events", PER_MINUTE, 60)
        if blocked is not None:
            return blocked
        raw = await body_up_to(request, MAX_BYTES)
        try:
            body = json.loads(raw or b"")
            visit = str(uuid.UUID(body["visit"]))
            sent = body["events"]
            if not isinstance(sent, list) or not 0 < len(sent) <= MAX_EVENTS:
                raise ValueError("events")
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return JSONResponse(status_code=400, content={"error": "bad_events"})
        for e in sent:
            name = e.get("name") if isinstance(e, dict) else None
            if not isinstance(name, str) or name not in PAGE_EVENTS:
                continue
            try:  # one bad event (an older page, say) doesn't lose the others
                data = clean(name, e)
            except ValueError:
                continue
            events.record(name, visit, **data)
        return Response(status_code=204)

    return router

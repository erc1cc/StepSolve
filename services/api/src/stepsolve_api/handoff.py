"""Handing a photo from a phone to the desktop page that asked for it (phase 8).

    desktop: POST /api/handoff ─> {id, code}     shows the code as a QR link
    phone:   POST /api/handoff/<code>/photo      the picture is read, then dropped
    desktop: GET  /api/handoff/<id>              asks every second until it is there

Two separate secrets: whoever scans the QR code can add a photo but can't see what was
read, and the desktop's id never leaves the desktop. Both are random, live in Redis, and
expire after ten minutes. Only the text that was read is kept, never the picture.
"""

from __future__ import annotations

import json
import re
import secrets
from typing import Any

TTL_S = 600
MAX_PHOTOS = 10
SECRET = re.compile(r"^[A-Za-z0-9_-]{22,64}$")


class Expired(Exception):
    """No such handoff, or its ten minutes are up."""


class Handoffs:
    def __init__(self, client: Any) -> None:
        self.redis = client

    def start(self) -> dict[str, Any]:
        desktop, phone = secrets.token_urlsafe(24), secrets.token_urlsafe(16)
        pipe = self.redis.pipeline()
        pipe.set(f"handoff:{desktop}", json.dumps({"status": "waiting", "photo": 0}), ex=TTL_S)
        pipe.set(f"handoff-code:{phone}", desktop, ex=TTL_S)
        pipe.execute()
        return {"id": desktop, "code": phone, "expires_in": TTL_S}

    def status(self, desktop: str) -> dict[str, Any]:
        raw = self.redis.get(f"handoff:{desktop}") if SECRET.match(desktop) else None
        if raw is None:
            raise Expired
        out: dict[str, Any] = json.loads(raw)
        return out

    def _desktop(self, code: str) -> str:
        raw = self.redis.get(f"handoff-code:{code}") if SECRET.match(code) else None
        if raw is None:
            raise Expired
        return raw.decode() if isinstance(raw, bytes) else str(raw)

    def _put(self, desktop: str, body: dict[str, Any]) -> None:
        # Keep the original expiry; if it has just passed, leave nothing behind.
        self.redis.set(f"handoff:{desktop}", json.dumps(body), keepttl=True, xx=True)

    def opened(self, code: str) -> None:
        """The phone has the page open: the desktop can say so."""
        desktop = self._desktop(code)
        now = self.status(desktop)
        if now["status"] == "waiting":
            self._put(desktop, {**now, "status": "opened"})

    def reading(self, code: str) -> int:
        """A photo has arrived. Its number, so a late answer can't replace a newer one."""
        desktop = self._desktop(code)
        photo = int(self.status(desktop)["photo"]) + 1
        if photo > MAX_PHOTOS:
            raise Expired
        self._put(desktop, {"status": "reading", "photo": photo})
        return photo

    def finish(self, code: str, photo: int, result: dict[str, Any]) -> None:
        desktop = self._desktop(code)
        if int(self.status(desktop)["photo"]) == photo:
            self._put(desktop, {**result, "photo": photo})

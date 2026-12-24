"""Length-prefixed JSON frames over pipes: 4-byte big-endian length, then UTF-8 JSON."""

from __future__ import annotations

import json
import os
import struct
from typing import Any

HEADER = struct.Struct(">I")


class FrameError(Exception):
    pass


def encode(obj: Any, limit: int) -> bytes:
    body = json.dumps(obj, separators=(",", ":")).encode()
    if len(body) > limit:
        raise FrameError(f"frame of {len(body)} bytes is over the {limit}-byte limit")
    return HEADER.pack(len(body)) + body


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]


def read_exact(fd: int, n: int) -> bytes | None:
    """Blocking read of exactly n bytes; None on end of file."""
    chunks, got = [], 0
    while got < n:
        chunk = os.read(fd, n - got)
        if not chunk:
            return None
        chunks.append(chunk)
        got += len(chunk)
    return b"".join(chunks)


def read_frame(fd: int, limit: int) -> Any | None:
    head = read_exact(fd, HEADER.size)
    if head is None:
        return None
    (size,) = HEADER.unpack(head)
    if size > limit:
        raise FrameError(f"frame of {size} bytes is over the {limit}-byte limit")
    body = read_exact(fd, size)
    if body is None:
        return None
    return json.loads(body)


class FrameBuffer:
    """Collects bytes from a non-blocking pipe and yields complete frames."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.data = bytearray()

    def feed(self, chunk: bytes) -> list[Any]:
        self.data.extend(chunk)
        frames = []
        while len(self.data) >= HEADER.size:
            (size,) = HEADER.unpack_from(self.data)
            if size > self.limit:
                raise FrameError(f"frame of {size} bytes is over the {self.limit}-byte limit")
            if len(self.data) < HEADER.size + size:
                break
            body = bytes(self.data[HEADER.size : HEADER.size + size])
            del self.data[: HEADER.size + size]
            frames.append(json.loads(body))
        return frames

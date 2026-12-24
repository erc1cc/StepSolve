"""Errors the core package raises on bad input. Nothing else ever escapes the parser."""

from __future__ import annotations


class ParseError(ValueError):
    """Input that can't be read, with the span that caused it.

    ``position`` and ``length`` are offsets into the original input string, so the
    confirm screen can highlight the exact characters.
    """

    def __init__(self, message: str, position: int, length: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.position = position
        self.length = length

    def __str__(self) -> str:
        return f"{self.message} (at {self.position})"

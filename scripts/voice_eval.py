"""Speech end to end (phase 8): macOS voices ─> Amazon Transcribe ─> Claude ─> LaTeX.

    make voice-eval

Speaks golden/spoken.json with a few different voices, streams each at the speed it is
spoken, as the page does, and checks that the problem that comes back is the one that was
said (same canonical form). Uses your AWS login and Claude API key; about $0.03.

macOS only. Synthetic speech is clearer than a person, so read the score as an upper bound.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path

from stepsolve_ai.reading import ClaudeReader, ReadingService
from stepsolve_ai.transcribe import BYTES_PER_SECOND, CHUNK_BYTES, AwsTranscriber
from stepsolve_core import ParseError, canonicalize, parse

ROOT = Path(__file__).resolve().parent.parent
VOICES = ["Samantha", "Daniel", "Fred", "Flo (English (US))"]
AT_ONCE = 4


def speak(text: str, voice: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "a.wav"
        subprocess.run(  # noqa: S603
            ["/usr/bin/say", "-v", voice, "--data-format=LEI16@16000", "-o", str(wav), text],
            check=True,
        )
        data = wav.read_bytes()
    return data[data.index(b"data") + 8 :]


def form(latex: str) -> str | None:
    try:
        return canonicalize(parse(latex)).hash
    except ParseError:
        return None


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="don't ask before spending")
    args = ap.parse_args()
    cases = json.loads((ROOT / "golden/spoken.json").read_text())["cases"]
    spoken = [speak(c["say"], VOICES[i % len(VOICES)]) for i, c in enumerate(cases)]
    seconds = sum(map(len, spoken)) / BYTES_PER_SECOND
    if not args.yes:
        ask = f"Send {seconds:.0f} s of speech to Transcribe and Claude (about $0.03)? [y/N] "
        if input(ask).strip().lower() != "y":
            return
    region = os.environ.get("AWS_DEFAULT_REGION", "us-east-2")
    transcriber = AwsTranscriber(region)
    reading = ReadingService(ClaudeReader.from_env(os.environ.get("LLM", "anthropic")))
    slots = asyncio.Semaphore(AT_ONCE)

    async def one(case: dict[str, str], pcm: bytes) -> tuple[bool, float]:
        finished = 0.0

        async def microphone() -> AsyncIterator[bytes]:
            nonlocal finished
            for i in range(0, len(pcm), CHUNK_BYTES):
                yield pcm[i : i + CHUNK_BYTES]
                await asyncio.sleep(CHUNK_BYTES / BYTES_PER_SECOND)
            finished = time.perf_counter()

        async def ignore(heard: str) -> None:
            pass

        async with slots:
            heard, found = "", []
            try:
                heard = await transcriber.transcribe(microphone(), ignore)
                found = await asyncio.to_thread(reading.speech, heard)
            except Exception as exc:  # noqa: BLE001 - a failed case is a result too
                heard = heard or f"({type(exc).__name__}: {exc})"
            waited = time.perf_counter() - finished
        wanted = form(case["latex"])
        ok = len(found) == 1 and form(found[0]["latex"]) == wanted
        print("ok  " if ok else "MISS", case["say"], "\n       heard:", heard)
        if not ok:
            print("       wanted:", case["latex"], " got:", [f["latex"] for f in found])
        return ok, waited

    results = await asyncio.gather(*(one(c, p) for c, p in zip(cases, spoken, strict=True)))
    print(f"\n{sum(ok for ok, _ in results)} of {len(results)} read correctly")
    waits = sorted(w for _, w in results)
    print(f"after the last word: {statistics.median(waits):.2f} s median, {waits[-1]:.2f} s worst")


if __name__ == "__main__":
    asyncio.run(main())

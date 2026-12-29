"""How well is each reader reading? Scores the image golden set (golden/images.json).

    make read-eval                                      # Claude; about 2 cents, asks first
    make ocr-eval                                       # the open-source model; free

A picture is read correctly when the result has the same canonical form as the expected
problem, so x+1 and 1+x are the same but a wrong digit is not. "Parses" counts anything
our parser takes, right or wrong. Pictures go through the same cleanup as real uploads.

Exit code 0 always: this is a measurement, not a gate.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from stepsolve_ai.budget import Prices
from stepsolve_ai.images import clean
from stepsolve_ai.llm import ModelError
from stepsolve_ai.reading import ClaudeReader, tidy
from stepsolve_core import ParseError, canonicalize, parse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services/ocr"))

Read = Callable[[bytes], tuple[list[str], int, int]]


def form(latex: str) -> str | None:
    try:
        return canonicalize(parse(tidy(latex))).hash
    except ParseError:
        return None


def claude() -> Read:
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")
    reader = ClaudeReader.from_env(os.environ.get("LLM", "anthropic"))

    def read(jpeg: bytes) -> tuple[list[str], int, int]:
        r = reader.image(jpeg)
        return r.problems, r.input_tokens, r.output_tokens

    return read


def open_source() -> Read:
    from reader import FormulaReader  # type: ignore[import-not-found]  # noqa: PLC0415

    model = FormulaReader(threads=2)  # about what a 3 GB Lambda gets
    return lambda jpeg: ([model.read(jpeg)["latex"]], 0, 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("reader", choices=["claude", "open-source"])
    ap.add_argument("--yes", action="store_true", help="don't ask before spending")
    args = ap.parse_args()
    cases = json.loads((ROOT / "golden/images.json").read_text())["cases"]
    if args.reader == "claude" and not args.yes:
        answer = input(f"Send {len(cases)} pictures to Claude (about $0.02)? [y/N] ")
        if answer.strip().lower() != "y":
            return
    read = claude() if args.reader == "claude" else open_source()

    def one(case: dict[str, str]) -> tuple[dict[str, str], list[str], float, int, int]:
        jpeg = clean((ROOT / "golden/images" / case["file"]).read_bytes())
        start = time.perf_counter()
        try:
            found, tokens_in, tokens_out = read(jpeg)
        except ModelError as exc:
            found, tokens_in, tokens_out = [f"({exc})"], exc.input_tokens, exc.output_tokens
        return case, found, time.perf_counter() - start, tokens_in, tokens_out

    # The local model is timed one at a time; Claude's calls don't slow each other down.
    with ThreadPoolExecutor(8 if args.reader == "claude" else 1) as pool:
        results = list(pool.map(one, cases))

    right: dict[str, list[bool]] = defaultdict(list)
    parses = 0
    for case, found, _, _, _ in results:
        got = form(found[0]) if len(found) == 1 else None
        parses += got is not None
        ok = got is not None and got == form(case["latex"])
        right[case["style"]].append(ok)
        if not ok:
            print(f"  {case['file']}\n     wanted {case['latex']}\n     read   {found}")
    print(f"\n{args.reader}: read correctly")
    for style, oks in right.items():
        print(f"  {style:12} {sum(oks):3} of {len(oks)}")
    total = [ok for oks in right.values() for ok in oks]
    print(f"  {'all':12} {sum(total):3} of {len(total)}   (parses: {parses})")
    times = sorted(r[2] for r in results)
    print(f"  time         {statistics.median(times):.2f} s median, {times[-3]:.2f} s p95")
    if args.reader == "claude":
        cost = Prices.from_env().cost(sum(r[3] for r in results), sum(r[4] for r in results))
        print(f"  cost         ${cost:.4f}, ${cost / len(results):.5f} a picture")


if __name__ == "__main__":
    main()

"""How well does the model propose methods that pass the check? (phase 7)

    make llm-eval                   # asks before spending anything
    uv run python scripts/llm_eval.py --yes --limit 10

For each typed golden problem the model can take (golden/typed.json), this finds the
solver's own methods, asks the real model (Claude Haiku 5.5 on the Claude API, with
ANTHROPIC_API_KEY or an ``ant auth login`` profile; LLM=bedrock for Bedrock) for more,
and checks every proposed method exactly as the worker does.
It reports how many were proposed and how many passed, why the rest failed, and what
it cost. Without passages from the textbook corpus, so it measures the model alone.

This calls a paid API: about $0.10 for the whole set at Haiku 5.5's list price.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from stepsolve_ai.budget import Prices
from stepsolve_ai.llm import ClaudeModel, ModelError
from stepsolve_core import parse
from stepsolve_core.jobs import PROPOSAL_KINDS
from stepsolve_core.solve import solve
from stepsolve_core.solve.proposal import check_proposal

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "typed.json"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--yes", action="store_true", help="spend the money without asking")
    ap.add_argument("--limit", type=int, default=0, help="only the first N problems")
    args = ap.parse_args()
    cases = [c for c in json.loads(GOLDEN.read_text())["cases"] if c["kind"] in PROPOSAL_KINDS]
    if args.limit:
        cases = cases[: args.limit]
    if not args.yes:
        answer = input(f"Ask the model about {len(cases)} problems (about $0.10 at most)? [y/N] ")
        if answer.strip().lower() != "y":
            return 1
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")
    os.environ.setdefault("LLM", "anthropic")
    model = ClaudeModel.from_env(os.environ["LLM"])
    prices = Prices.from_env()
    proposed = passed = calls = failed_calls = 0
    tokens_in = tokens_out = 0
    reasons: Counter[str] = Counter()
    seconds: list[float] = []
    for c in cases:
        existing = [m["name"] for m in solve(parse(c["input"]))["methods"]]
        t0 = time.perf_counter()
        try:
            reply = model.propose(c["input"], c["kind"], existing, [])
        except ModelError as exc:
            failed_calls += 1
            tokens_in += exc.input_tokens
            tokens_out += exc.output_tokens
            print(f"{c['id']:28} model error: {exc}")
            continue
        seconds.append(time.perf_counter() - t0)
        calls += 1
        tokens_in += reply.input_tokens
        tokens_out += reply.output_tokens
        result = check_proposal(c["input"], reply.proposal)
        n = len(reply.proposal.get("methods", []) or [])
        ok = len(result["methods"])
        proposed += n
        passed += ok
        for r in result["rejected"]:
            reasons[r["reason"].split(":")[0]] += 1
        names = ", ".join(m["name"] for m in result["methods"]) or "-"
        print(f"{c['id']:28} {ok}/{n} passed  {seconds[-1]:4.1f} s  {names}")
    cost = prices.cost(tokens_in, tokens_out)
    print()
    print(f"problems {len(cases)}, calls {calls}, failed calls {failed_calls}")
    print(f"methods proposed {proposed}, passed the check {passed}", end="")
    print(f" ({100 * passed / proposed:.0f}%)" if proposed else "")
    if seconds:
        seconds.sort()
        print(f"model time p50 {seconds[len(seconds) // 2]:.1f} s, max {seconds[-1]:.1f} s")
    print(f"tokens {tokens_in} in, {tokens_out} out: ${cost:.4f}")
    if reasons:
        print("why the rest failed:", ", ".join(f"{k} ({v})" for k, v in reasons.most_common()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

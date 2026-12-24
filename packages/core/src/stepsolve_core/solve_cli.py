"""``stepsolve-solve '<problem>'``: every verified method for a problem.

This runs the solver in-process with no sandbox, for local use. The worker runs the same
solver inside the sandboxed pool (``stepsolve_sandbox``).
"""

from __future__ import annotations

import argparse
import json
import sys

from stepsolve_core import ParseError, parse
from stepsolve_core.solve import solve


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="stepsolve-solve", description=__doc__)
    ap.add_argument("problem", help="LaTeX or plain text, e.g. '\\int x e^x\\,dx'")
    ap.add_argument("--json", action="store_true", help="print the full JSON result")
    ap.add_argument("--rejected", action="store_true", help="also list methods that failed")
    args = ap.parse_args(argv)
    try:
        tree = parse(args.problem)
    except ParseError as err:
        caret = " " * err.position + "^" * max(err.length, 1)
        print(f"error: {err.message}\n  {args.problem}\n  {caret}", file=sys.stderr)
        return 1
    out = solve(tree)
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    if out.get("error"):
        print(f"error: {out['error']}", file=sys.stderr)
        return 1
    print(f"{out['kind']}: {out['problem']}")
    print(f"answer: {out['answer']}")
    print(f"({out['timings_ms']['total']} ms)\n")
    if not out["methods"]:
        print("no verified method")
    for i, m in enumerate(out["methods"], 1):
        print(f"{i}. {m['name']}  ({m['step_count']} steps, verified)")
        print(f"   when: {m['when']}")
        for s in m["steps"]:
            shown = s["latex"] if s["latex"] is not None else s["note"]
            print(f"   - {s['rule']}: {shown}")
            if s["latex"] is not None and s["note"]:
                print(f"       [{s['note']}]")
        print()
    if args.rejected:
        for r in out["rejected"]:
            print(f"rejected {r['id']}: {r['reason']}")
    return 0 if out["methods"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

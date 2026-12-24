"""``stepsolve-parse '<problem>'``: show what the parser and canonicalizer make of an input."""

from __future__ import annotations

import argparse
import json
import sys

from stepsolve_core import ParseError, canonicalize, parse
from stepsolve_core.canonical import rename
from stepsolve_core.latex import to_latex


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="stepsolve-parse", description=__doc__)
    ap.add_argument("problem", help="LaTeX or plain text, e.g. '\\int_0^2 x^2\\,dx'")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    args = ap.parse_args(argv)

    try:
        tree = parse(args.problem)
    except ParseError as err:
        caret = " " * err.position + "^" * max(err.length, 1)
        print(f"error: {err.message}\n  {args.problem}\n  {caret}", file=sys.stderr)
        return 1
    c = canonicalize(tree)
    info = {
        "kind": c.kind,
        "tree": repr(tree),
        "canonical": c.key,
        "canonical_latex": to_latex(rename(c.tree, lambda n: c.names.get(n, n))),
        "names": c.names,
        "hash": c.hash,
    }
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        width = max(len(k) for k in info)
        for k, v in info.items():
            print(f"{k:>{width}}  {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

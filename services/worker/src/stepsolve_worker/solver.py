"""What runs inside a sandboxed worker: parse, then solve (or check proposed methods)."""

from __future__ import annotations

from typing import Any

from stepsolve_core import ParseError, parse
from stepsolve_core.solve import solve
from stepsolve_core.solve.proposal import check_proposal

# Solved once in the supervisor before it forks, so every worker starts with SymPy and
# the solver modules imported and their caches warm (shared copy-on-write).
WARM_UP = (
    r"\int x e^x\,dx",
    r"\frac{d}{dx}\frac{x^2+1}{x-1}",
    r"\lim_{x\to 0}\frac{\sin x}{x}",
    r"x^2-5x+6=0",
    r"x+y=3, x-y=1",
    r"\operatorname{eigenvalues}\begin{pmatrix}2&1\\1&2\end{pmatrix}",
    r"\int_0^1 \sqrt{1-x^2}\,dx",
)


def handle(payload: dict[str, Any]) -> dict[str, Any]:
    latex = payload.get("latex")
    if not isinstance(latex, str):
        return {"error": "no problem given", "methods": []}
    if "proposal" in payload:  # phase 7: check a model's methods for this problem
        try:
            return check_proposal(latex, payload["proposal"])
        except ParseError as err:
            return {"error": err.message, "methods": [], "rejected": []}
    try:
        tree = parse(latex)
    except ParseError as err:
        return {"error": err.message, "position": err.position, "length": err.length, "methods": []}
    return solve(tree)


def warm() -> None:
    for latex in WARM_UP:
        handle({"latex": latex})
    handle({"latex": WARM_UP[0], "proposal": {"methods": []}})

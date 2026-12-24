"""States -> LaTeX for KaTeX."""

from __future__ import annotations

from typing import Any

import sympy as sp

from stepsolve_core.solve.model import (
    Aug,
    Disj,
    EigenPairs,
    SolSet,
    Span,
    Sys,
    SysSol,
    Text,
)
from stepsolve_core.to_sympy import SympyMatrixOp


def latex(e: Any) -> str:
    """SymPy's LaTeX, with \\ln for natural log (our input reads \\log as base 10)."""
    return str(sp.latex(e, ln_notation=True))


def tex(state: Any, plus_c: bool = False) -> str:
    """LaTeX for one state. ``plus_c`` adds the constant of integration."""
    out = _tex(state)
    if plus_c and not _has_integral(state):
        out += " + C"
    return out


def _tex(state: Any) -> str:
    match state:
        case Disj(eqs):
            return r" \quad\text{or}\quad ".join(_tex(e) for e in eqs)
        case SolSet(var, values):
            if not values:
                return r"\text{no real solutions}"
            return r" \quad\text{or}\quad ".join(f"{latex(var)} = {latex(v)}" for v in values)
        case Sys(eqs):
            return r"\begin{cases} " + r" \\ ".join(_tex(e) for e in eqs) + r" \end{cases}"
        case SysSol(values, none):
            if none:
                return r"\text{no solution}"
            return r",\quad ".join(
                rf"{latex(k)} \text{{ is free}}" if k == v else f"{latex(k)} = {latex(v)}"
                for k, v in values
            )
        case Aug(matrix, split):
            cols = "c" * split + "|" + "c" * (matrix.cols - split)
            rows = r" \\ ".join(
                " & ".join(latex(matrix[i, j]) for j in range(matrix.cols))
                for i in range(matrix.rows)
            )
            return rf"\left[\begin{{array}}{{{cols}}} {rows} \end{{array}}\right]"
        case Text(words, _):
            return words
        case Span(vectors):
            if not vectors:
                return r"\left\{ \mathbf{0} \right\}"
            inner = ", ".join(latex(v) for v in vectors)
            return rf"\operatorname{{span}}\left\{{ {inner} \right\}}"
        case EigenPairs(pairs):
            return r" \\ ".join(rf"\lambda = {latex(lam)}:\ {_tex(span)}" for lam, span in pairs)
        case SympyMatrixOp(op, matrix):
            name = {"nullspace": "null"}.get(op, op)
            return rf"\operatorname{{{name}}} {latex(matrix)}"
        case tuple() | list():
            return r",\quad ".join(_tex(s) for s in state)
    return latex(state)


def _has_integral(state: Any) -> bool:
    return isinstance(state, sp.Basic) and state.has(sp.Integral)

"""Row reduction that records each operation, so it can be shown and checked.

Each pivot column becomes one step: the operations used on it (as LaTeX) and the matrix
after them. Every operation is invertible, so each step is row-equivalent to the last,
which is exactly what the verifier checks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import sympy as sp

from stepsolve_core.solve.render import latex

Mode = Literal["jordan", "forward", "fraction_free", "back"]


@dataclass(frozen=True)
class Op:
    kind: Literal["swap", "scale", "add", "comb"]
    i: int  # the row that changes
    j: int = -1  # the other row (swap, add, comb)
    k: Any = 1  # scale factor, or multiple of row j
    m: Any = 1  # comb only: R_i -> m·R_i + k·R_j

    def apply(self, a: Any) -> Any:
        a = sp.Matrix(a)
        if self.kind == "swap":
            a.row_swap(self.i, self.j)
        elif self.kind == "scale":
            a[self.i, :] = self.k * a[self.i, :]
        elif self.kind == "add":
            a[self.i, :] = a[self.i, :] + self.k * a[self.j, :]
        else:
            a[self.i, :] = self.m * a[self.i, :] + self.k * a[self.j, :]
        return a.applyfunc(lambda e: e if e.is_Rational else sp.simplify(e))

    def tex(self) -> str:
        r = f"R_{{{self.i + 1}}}"
        s = f"R_{{{self.j + 1}}}"
        if self.kind == "swap":
            return rf"{r} \leftrightarrow {s}"
        if self.kind == "scale":
            return rf"{r} \to {_coef(self.k)}{r}"
        if self.kind == "add":
            return rf"{r} \to {r} {_signed(self.k)}{s}"
        return rf"{r} \to {_coef(self.m)}{r} {_signed(self.k)}{s}"


def _coef(k: Any) -> str:
    if k == 1:
        return ""
    if k == -1:
        return "-"
    t = latex(k)
    return t if k.is_Atom else rf"\left({t}\right)"


def _signed(k: Any) -> str:
    if k.could_extract_minus_sign():
        return f"- {_coef(-k)}"
    return f"+ {_coef(k)}"


@dataclass(frozen=True)
class Stage:
    title: str
    ops: tuple[Op, ...]
    matrix: Any

    def note(self) -> str:
        return r",\quad ".join(op.tex() for op in self.ops)


def _pivot_row(a: Any, col: int, start: int) -> int | None:
    rows = [r for r in range(start, a.rows) if a[r, col] != 0]
    if not rows:
        return None
    ones = [r for r in rows if a[r, col] in (1, -1)]
    return ones[0] if ones else rows[0]


def reduce(a: Any, mode: Mode, pivot_cols: int | None = None) -> list[Stage]:
    """Stages of row reduction. ``pivot_cols`` limits pivots to the first columns
    (the coefficient part of an augmented matrix)."""
    a = sp.Matrix(a)
    ncols = pivot_cols if pivot_cols is not None else a.cols
    stages: list[Stage] = []
    row = 0
    for col in range(ncols):
        if row >= a.rows:
            break
        pr = _pivot_row(a, col, row)
        if pr is None:
            continue
        ops: list[Op] = []
        if pr != row:
            ops.append(Op("swap", row, pr))
            a = ops[-1].apply(a)
        piv = a[row, col]
        if mode == "jordan" and piv != 1:
            ops.append(Op("scale", row, k=1 / piv))
            a = ops[-1].apply(a)
            piv = sp.Integer(1)
        targets = range(a.rows) if mode == "jordan" else range(row + 1, a.rows)
        for r in targets:
            if r == row or a[r, col] == 0:
                continue
            if mode == "fraction_free":
                g = sp.gcd(piv, a[r, col])
                ops.append(Op("comb", r, row, k=-a[r, col] / g, m=piv / g))
            else:
                ops.append(Op("add", r, row, k=-a[r, col] / piv))
            a = ops[-1].apply(a)
        if ops:
            what = "Clear the column" if mode == "jordan" else "Eliminate below the pivot"
            stages.append(Stage(f"{what} (column {col + 1})", tuple(ops), a))
        row += 1
    return stages


def back_phase(a: Any, pivot_cols: int | None = None) -> list[Stage]:
    """From echelon form to reduced echelon form: pivots to 1, then clear above them."""
    a = sp.Matrix(a)
    ncols = pivot_cols if pivot_cols is not None else a.cols
    pivots = []
    for r in range(a.rows):
        cols = [c for c in range(ncols) if a[r, c] != 0]
        if cols:
            pivots.append((r, cols[0]))
    stages: list[Stage] = []
    for r, c in reversed(pivots):
        ops: list[Op] = []
        if a[r, c] != 1:
            ops.append(Op("scale", r, k=1 / a[r, c]))
            a = ops[-1].apply(a)
        for above in range(r):
            if a[above, c] != 0:
                ops.append(Op("add", above, r, k=-a[above, c]))
                a = ops[-1].apply(a)
        if ops:
            stages.append(Stage(f"Back-substitute (column {c + 1})", tuple(ops), a))
    return stages


def pivot_columns(a: Any, pivot_cols: int | None = None) -> list[int]:
    ncols = pivot_cols if pivot_cols is not None else a.cols
    out = []
    for r in range(a.rows):
        cols = [c for c in range(ncols) if a[r, c] != 0]
        if cols:
            out.append(cols[0])
    return out

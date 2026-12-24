"""Linear system methods: substitution, elimination, augmented-matrix row reduction,
Cramer's rule, and the inverse matrix."""

from __future__ import annotations

from typing import Any

import sympy as sp

from stepsolve_core.solve.calculus import Unsupported, simplest
from stepsolve_core.solve.model import Aug, Frac, Method, Problem, Step, Sys, SysSol
from stepsolve_core.solve.render import latex
from stepsolve_core.solve.rowops import Stage, pivot_columns, reduce

MAX_CRAMER = 3


def eq(lhs: Any, rhs: Any) -> Any:
    return sp.Eq(lhs, rhs, evaluate=False)


def _linear(p: Problem) -> tuple[Any, Any, list[Any]] | None:
    variables = list(p.symbols)
    exprs = [e.lhs - e.rhs for e in p.obj.eqs]
    try:
        a, b = sp.linear_eq_to_matrix(exprs, variables)
    except (sp.NonlinearError, ValueError):
        return None
    return a, b, variables


def _row_eq(row: Any, rhs: Any, variables: list[Any]) -> Any:
    lhs = sp.Add(*[c * v for c, v in zip(row, variables, strict=True)])
    return eq(lhs, rhs)


def _sys_from(m: Any, variables: list[Any], keep_zero: bool = False) -> Sys:
    n = len(variables)
    eqs = []
    for i in range(m.rows):
        row, rhs = list(m[i, :n]), m[i, n]
        if all(c == 0 for c in row) and rhs == 0 and not keep_zero:
            continue
        eqs.append(_row_eq(row, rhs, variables))
    return Sys(tuple(eqs))


def read_solution(rref: Any, variables: list[Any]) -> SysSol:
    """The solution set from a reduced augmented matrix (free variables stand for
    themselves, so a family of solutions is still one exact description)."""
    n = len(variables)
    for i in range(rref.rows):
        if all(rref[i, j] == 0 for j in range(n)) and rref[i, n] != 0:
            return SysSol((), none=True)
    pivots = pivot_columns(rref, n)
    values = {v: v for v in variables}
    for i, c in enumerate(pivots):
        values[variables[c]] = rref[i, n] - sum(
            rref[i, j] * variables[j] for j in range(n) if j not in pivots
        )
    return SysSol(tuple((v, simplest(values[v])) for v in variables))


def _unique(p: Problem) -> tuple[Any, Any, list[Any]] | None:
    lin = _linear(p)
    if lin is None:
        return None
    a, b, variables = lin
    if a.rows != a.cols or a.det() == 0:
        return None
    return a, b, variables


# -- augmented matrix ----------------------------------------------------------------


def row_reduction(p: Problem) -> Method | None:
    lin = _linear(p)
    if lin is None:
        return None
    a, b, variables = lin
    n = len(variables)
    m = a.row_join(b)
    steps = [
        Step(
            "Augmented matrix",
            "One row per equation: the coefficients, then the right-hand side.",
            Aug(m, n),
        )
    ]
    current = m
    for stage in reduce(m, "jordan", n):
        steps.append(_stage_step(stage, n))
        current = stage.matrix
    sol = read_solution(current, variables)
    why = (
        "A row 0 = c with c ≠ 0 means the equations contradict each other."
        if sol.none
        else "Each row now says one variable equals a number (free variables can be anything)."
    )
    steps.append(Step("Read off the solution", why, sol))
    return Method(
        "row_reduction",
        "Augmented matrix (Gauss-Jordan)",
        "Any linear system, especially with three or more unknowns.",
        p.obj,
        steps,
        sol,
    )


def _stage_step(stage: Stage, split: int | None) -> Step:
    return Step(
        stage.title,
        "Row operations don't change the solutions.",
        Aug(stage.matrix, split) if split is not None else stage.matrix,
        relation="row_equiv",
        note=stage.note(),
    )


# -- elimination ---------------------------------------------------------------------


def elimination(p: Problem) -> Method | None:
    found = _unique(p)
    if found is None:
        return None
    a, b, variables = found
    n = len(variables)
    m = a.row_join(b)
    steps: list[Step] = []
    current = m
    for stage in reduce(m, "fraction_free", n):
        current = stage.matrix
        steps.append(
            Step(
                "Eliminate a variable",
                "Multiply equations so one variable has opposite coefficients, then add.",
                _sys_from(current, variables),
                note=stage.note().replace("R_", r"\text{eq}_"),
            )
        )
    solved: dict[Any, Any] = {}
    for i in reversed(range(n)):
        row = current.row(i)
        c = next(j for j in range(n) if row[j] != 0)
        rest = sum(row[j] * solved[variables[j]] for j in range(c + 1, n))
        solved[variables[c]] = simplest((row[n] - rest) / row[c])
        state = Sys(
            tuple(
                eq(variables[j], solved[variables[j]])
                if variables[j] in solved
                else _row_eq(list(current.row(k)[:n]), current[k, n], variables)
                for k, j in enumerate(range(n))
            )
        )
        steps.append(
            Step(
                f"Solve for ${latex(variables[c])}$",
                "Back-substitute the values already found.",
                state,
            )
        )
    sol = SysSol(tuple((v, solved[v]) for v in variables))
    steps.append(Step("Solution", "Every variable is known.", sol))
    return Method(
        "elimination",
        "Elimination",
        "Two or three equations whose coefficients line up nicely.",
        p.obj,
        steps,
        sol,
    )


# -- substitution --------------------------------------------------------------------


def substitution(p: Problem) -> Method | None:
    lin = _unique(p)
    if lin is None or len(p.symbols) > 3:
        return None
    _, _, variables = lin
    rest = [e.lhs - e.rhs for e in p.obj.eqs]
    solved: list[tuple[Any, Any]] = []
    steps: list[Step] = []

    def state() -> Sys:
        shown = [eq(*_split(r, [v for v, _ in solved])) for r in rest]
        return Sys(tuple(shown + [eq(v, e) for v, e in solved]))

    while rest:
        choice = _pick(rest, [v for v in variables if v not in dict(solved)])
        if choice is None:
            return None
        k, v = choice
        expr = simplest(sp.solve(rest[k], v)[0])
        solved_expr = expr
        del rest[k]
        solved = [(w, simplest(e.subs(v, solved_expr))) for w, e in solved]
        solved.append((v, solved_expr))
        steps.append(
            Step(
                f"Solve for ${latex(v)}$",
                "Pick an equation where a variable is easy to get alone.",
                state(),
            )
        )
        if rest:
            rest = [sp.expand(r.subs(v, solved_expr)) for r in rest]
            steps.append(
                Step(
                    f"Substitute ${latex(v)} = {latex(solved_expr)}$",
                    "Replace it in the other equations: one fewer unknown.",
                    state(),
                )
            )
    values = dict(solved)
    sol = SysSol(tuple((v, simplest(values[v])) for v in variables))
    steps.append(Step("Back-substitute", "Put the values into the earlier expressions.", sol))
    return Method(
        "substitution",
        "Substitution",
        "One equation already has (or easily gives) a variable on its own.",
        p.obj,
        steps,
        sol,
    )


def _split(expr: Any, solved_vars: list[Any]) -> tuple[Any, Any]:
    const = expr.as_independent(*expr.free_symbols)[0] if expr.free_symbols else expr
    return sp.expand(expr - const), -const


def _pick(rest: list[Any], free: list[Any]) -> tuple[int, Any] | None:
    best = None
    for k, r in enumerate(rest):
        for v in free:
            c = sp.expand(r).coeff(v)
            if c == 0 or c.has(*free):
                continue
            score = (0 if c in (1, -1) else 1, len(sp.Add.make_args(r)))
            if best is None or score < best[0]:
                best = (score, k, v)
    return None if best is None else (best[1], best[2])


# -- Cramer's rule and the inverse ----------------------------------------------------


def cramer(p: Problem) -> Method | None:
    found = _unique(p)
    if found is None:
        return None
    a, b, variables = found
    n = len(variables)
    if n > MAX_CRAMER:
        return None
    det = a.det()
    im = sp.ImmutableMatrix(a)
    steps = [
        Step(
            "Determinant of the coefficients",
            "Cramer's rule works when this is not 0.",
            relation="note",
            note=rf"\det A = {latex(sp.Determinant(im))} = {latex(det)}",
            claims=((sp.Determinant(im), det),),
        )
    ]
    pairs = []
    for i, v in enumerate(variables):
        ai = a.copy()
        ai[:, i] = b
        pairs.append((v, Frac(sp.Determinant(sp.ImmutableMatrix(ai)), det)))
    steps.append(
        Step(
            "Cramer's rule",
            r"$x_i = \frac{\det A_i}{\det A}$, where $A_i$ has column i replaced by the "
            "right-hand side.",
            SysSol(tuple(pairs)),
        )
    )
    sol = SysSol(tuple((v, simplest(f.doit())) for v, f in pairs))
    steps.append(Step("Evaluate", "Work out each determinant and divide.", sol))
    return Method(
        "cramer",
        "Cramer's rule",
        "A small square system (2×2 or 3×3) with a nonzero determinant.",
        p.obj,
        steps,
        sol,
    )


def inverse_matrix(p: Problem) -> Method | None:
    found = _unique(p)
    if found is None:
        return None
    a, b, variables = found
    if len(variables) > MAX_CRAMER:
        return None
    inv = a.inv()
    x = inv * b
    ia, ib, iinv = (sp.ImmutableMatrix(m) for m in (a, b, inv))
    steps = [
        Step(
            "Matrix form",
            r"Write the system as $A\mathbf{x} = \mathbf{b}$.",
            relation="note",
            note=rf"A = {latex(ia)},\quad \mathbf{{b}} = {latex(ib)}",
        ),
        Step(
            "Inverse of A",
            r"Check: $A A^{-1} = I$.",
            relation="note",
            note=rf"A^{{-1}} = {latex(iinv)}",
            claims=((ia * iinv, sp.eye(a.rows)),),
        ),
        Step(
            r"Multiply: $\mathbf{x} = A^{-1}\mathbf{b}$",
            "Multiply both sides by the inverse on the left.",
            SysSol(tuple(zip(variables, list(x), strict=True))),
            note=rf"\mathbf{{x}} = {latex(iinv)}{latex(ib)}",
        ),
    ]
    sol = steps[-1].state
    return Method(
        "inverse_matrix",
        "Inverse matrix",
        r"Small square systems, or when you'll solve $A\mathbf{x} = \mathbf{b}$ for many b.",
        p.obj,
        steps,
        sol,
    )


METHODS = [substitution, elimination, row_reduction, cramer, inverse_matrix]

__all__ = ["METHODS", "Unsupported"]

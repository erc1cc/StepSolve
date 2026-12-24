"""Problem tree -> verified methods, as JSON for the UI.

``solve`` runs every method generator for the problem's kind, verifies each candidate
with ``Verifier`` and keeps at most ``MAX_METHODS`` that pass. If none does, SymPy's own
answer becomes a one-step "Direct answer" method, so the student always gets something
whenever SymPy can solve the problem at all.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import sympy as sp

from stepsolve_core.canonical import classify
from stepsolve_core.solve.calculus import Unsupported
from stepsolve_core.solve.model import (
    EigenPairs,
    Method,
    Problem,
    Relation,
    SolSet,
    Span,
    Step,
    Sys,
    SysSol,
    Text,
    value,
)
from stepsolve_core.solve.render import tex
from stepsolve_core.solve.verify import Verdict, Verifier
from stepsolve_core.to_sympy import Converter, SympyMatrixOp
from stepsolve_core.tree import Derivative, Expr, Integral, Limit

MAX_METHODS = 4
LAMBDA = sp.Symbol("lambda", real=True)

Generator = Callable[[Problem], Any]  # returns Method | list[Method] | None

VAR_PREFERENCE = ("x", "y", "z", "t", "u", "v", "w", "n")


def build_problem(tree: Expr) -> Problem:
    kind = classify(tree)
    conv = Converter(real=True)
    obj = conv.convert(tree)
    var = None
    if isinstance(tree, (Integral, Derivative, Limit)):
        var = conv.symbol(tree.var)
    if isinstance(tree, Integral) and isinstance(tree.body, Integral):
        _check_double(tree)
    if kind in ("system", "linear_system"):
        eqs = obj if isinstance(obj, tuple) else _matrix_equations(obj)
        obj = Sys(tuple(eqs))
    symbols = tuple(sorted(conv.symbols.values(), key=str))
    if kind == "equation":
        free = sorted((obj.lhs - obj.rhs).free_symbols, key=str)
        var = _pick_var(free)
    if kind in ("system", "linear_system"):
        free_set: set[Any] = set()
        for e in obj.eqs:
            free_set |= (e.lhs - e.rhs).free_symbols
        symbols = tuple(sorted(free_set, key=str))
    return Problem(kind, obj, var, symbols)


def _check_double(tree: Integral) -> None:
    inner = tree.body
    assert isinstance(inner, Integral)
    if isinstance(inner.body, Integral):
        raise Unsupported("triple integrals aren't supported yet")
    if tree.lower is None or inner.lower is None:
        raise Unsupported("a double integral needs bounds on both integrals")
    if inner.var == tree.var:
        raise Unsupported("the two integrals need different variables, like dy dx")


def _pick_var(free: list[Any]) -> Any:
    if not free:
        return None
    for name in VAR_PREFERENCE:
        for s in free:
            if s.name == name:
                return s
    return free[0]


def _matrix_equations(eq: Any) -> list[Any]:
    lhs, rhs = value(eq.lhs), value(eq.rhs)
    if lhs.shape != rhs.shape:
        raise Unsupported("the two sides have different shapes")
    return [sp.Eq(a, b) for a, b in zip(lhs, rhs, strict=True)]


# -- SymPy's own answer ----------------------------------------------------------------


NOT_INVERTIBLE = Text(r"\text{not invertible } (\det A = 0)", sp.Integer(0))


def reference(p: Problem) -> Any:
    """SymPy's answer, in the same state form the methods end in (None if it can't)."""
    try:
        return _reference(p)
    except (ArithmeticError, ValueError, NotImplementedError, TypeError):
        return None


def _reference(p: Problem) -> Any:
    o = p.obj
    if p.kind == "inverse" and o.args[0].det() == 0:
        return NOT_INVERTIBLE
    match p.kind:
        case "indefinite_integral" | "definite_integral" | "double_integral":
            return o  # compared by differentiating / numerically, never integrated here
        case "derivative" | "limit" | "determinant" | "inverse" | "transpose":
            return value(o)
        case "matrix_expression" | "expression":
            return value(o)
        case "equation":
            found = sp.solveset(value(o.lhs) - value(o.rhs), p.var, sp.S.Reals)
            if isinstance(found, sp.FiniteSet) or found == sp.S.EmptySet:
                return SolSet(p.var, tuple(sorted(found, key=sp.default_sort_key)))
            return None
        case "system" | "linear_system":
            return _system_reference(p)
        case "rref":
            return o.matrix.rref()[0]
        case "rank":
            return sp.Integer(o.matrix.rank())
        case "nullspace":
            return Span(tuple(o.matrix.nullspace()))
        case "eigenvalues":
            vals = o.matrix.eigenvals()
            return SolSet(LAMBDA, tuple(sorted(vals, key=sp.default_sort_key)))
        case "eigenvectors":
            pairs = o.matrix.eigenvects()
            return EigenPairs(tuple((lam, Span(tuple(vs))) for lam, _, vs in pairs))
    return None


def _system_reference(p: Problem) -> Any:
    exprs = [value(e.lhs) - value(e.rhs) for e in p.obj.eqs]
    variables = list(p.symbols)
    try:
        found = sp.linsolve(exprs, variables)
    except sp.NonlinearError:
        sols = sp.solve(exprs, variables, dict=True)
        if len(sols) != 1:
            return None
        return SysSol(tuple((v, sols[0].get(v, v)) for v in variables))
    if found == sp.S.EmptySet:
        return SysSol((), none=True)
    (tup,) = tuple(found)
    return SysSol(tuple(zip(variables, tup, strict=True)))


def direct(p: Problem, ref: Any) -> Method | None:
    """SymPy's answer as a one-step method."""
    if ref is None:
        return None
    answer = ref
    if p.kind == "indefinite_integral":
        answer = sp.integrate(p.obj.function, p.var)
        if answer.has(sp.Integral):
            return None
    elif p.kind in ("definite_integral", "double_integral"):
        answer = p.obj.doit()
        if answer.has(sp.Integral):
            return None
    relation: Relation = "setup" if isinstance(p.obj, SympyMatrixOp) else "equal"
    step = Step(
        "Compute",
        "SymPy computes the answer directly; it is checked like any step.",
        answer,
        relation=relation,
    )
    return Method(
        "direct",
        "Direct answer",
        "When you only need the answer, or want to check your own work.",
        p.obj,
        [step],
        answer,
    )


# -- running methods -------------------------------------------------------------------


def generators(kind: str) -> Sequence[Generator]:
    from stepsolve_core.solve import (  # noqa: PLC0415 - avoids an import cycle
        derivatives,
        double,
        equations,
        expressions,
        integrals,
        limits,
        linalg,
        systems,
    )

    table: dict[str, Sequence[Generator]] = {
        "indefinite_integral": integrals.METHODS,
        "definite_integral": integrals.METHODS,
        "double_integral": double.METHODS,
        "derivative": derivatives.METHODS,
        "limit": limits.METHODS,
        "equation": equations.METHODS,
        "system": systems.METHODS,
        "linear_system": systems.METHODS,
        "expression": expressions.METHODS,
        **linalg.METHODS,
    }
    return table.get(kind, [])


@dataclass
class Run:
    problem: Problem
    reference: Any
    methods: list[tuple[Method, Verdict]] = field(default_factory=list)
    rejected: list[dict[str, str]] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)


def run(p: Problem, max_methods: int = MAX_METHODS) -> Run:
    """Generate and verify methods; keep at most ``max_methods`` that pass."""
    out = Run(p, reference(p))
    if out.reference is None:
        return out
    verifier = Verifier(p, out.reference)
    for gen in generators(p.kind):
        if len(out.methods) >= max_methods:
            break
        t0 = time.perf_counter()
        name = gen.__name__
        try:
            made = gen(p)
        except Unsupported as exc:
            out.rejected.append({"id": name, "reason": f"not applicable: {exc}"})
            made = None
        except (ArithmeticError, TypeError, ValueError, NotImplementedError) as exc:
            out.rejected.append({"id": name, "reason": f"crashed: {type(exc).__name__}: {exc}"})
            made = None
        candidates = made if isinstance(made, list) else [made] if made is not None else []
        for m in candidates:
            if len(out.methods) >= max_methods:
                break
            verdict = verifier.verify(m)
            if verdict.ok:
                out.methods.append((m, verdict))
            else:
                out.rejected.append({"id": m.id, "reason": f"failed check at {verdict.reason}"})
        out.timings[name] = round((time.perf_counter() - t0) * 1000, 2)
    if not out.methods:
        d = direct(p, out.reference)
        if d is not None:
            verdict = verifier.verify(d)
            if verdict.ok:
                out.methods.append((d, verdict))
            else:
                out.rejected.append({"id": "direct", "reason": verdict.reason})
    return out


def solve(tree: Expr, max_methods: int = MAX_METHODS) -> dict[str, Any]:
    """Every verified method for a problem, as JSON-ready data."""
    started = time.perf_counter()
    try:
        p = build_problem(tree)
    except (Unsupported, ValueError, TypeError) as exc:
        return {"kind": classify(tree), "error": f"can't set up this problem: {exc}", "methods": []}
    result = run(p, max_methods)
    plus_c = p.kind == "indefinite_integral"
    answer = result.methods[0][0].answer if result.methods else result.reference
    return {
        "kind": p.kind,
        "problem": tex(p.obj),
        "answer": tex(answer, plus_c) if answer is not None else None,
        "methods": [_method_json(m, v, plus_c) for m, v in result.methods],
        "rejected": result.rejected,
        "timings_ms": {
            **result.timings,
            "total": round((time.perf_counter() - started) * 1000, 2),
        },
    }


def _method_json(m: Method, verdict: Verdict, plus_c: bool) -> dict[str, Any]:
    hows = {c.step: c.how for c in verdict.checks}
    steps = []
    for i, s in enumerate(m.steps):
        steps.append(
            {
                "rule": s.rule,
                "why": s.why,
                "latex": None if s.relation == "note" else tex(s.state, plus_c),
                "note": s.note,
                "checked": hows.get(i, ""),
            }
        )
    return {
        "id": m.id,
        "name": m.name,
        "when": m.when,
        "steps": steps,
        "step_count": len(steps),
        "answer": tex(m.answer, plus_c),
        "verified": True,
    }

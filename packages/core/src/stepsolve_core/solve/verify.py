"""Check a method: every step against the one before, and the answer against SymPy's.

Two expressions are compared in this order:

1. **exact**: structurally equal, or ``cancel(expand(a - b)) == 0`` (cheap, rational).
2. **numeric**: evaluated at fixed real points of both signs to 30 digits. Equal at
   every point where both are real, with at least ``MIN_POINTS`` such points. This is
   the standard randomized identity test: a wrong step agrees at a random point only by
   coincidence, and we never accept one that disagrees anywhere.

Anything we can't decide counts as a failure: an unverified method never reaches the
student. Each passing check records which test passed, so the UI can say how a step was
verified.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import sympy as sp

from stepsolve_core.solve.model import (
    Aug,
    Disj,
    EigenPairs,
    Method,
    Problem,
    SolSet,
    Span,
    Step,
    Sys,
    SysSol,
    Text,
    unwrap,
    value,
)

MIN_POINTS = 6
EXACT_OPS_LIMIT = 300  # skip the symbolic attempt on big expressions
REL_TOL = sp.Float("1e-12", 30)
# Irrational-looking points, alternating sign and spread over several scales, so that
# functions that agree only for x > 0 (|x| and x, sqrt(x^2) and x) are told apart early.
SAMPLE_VALUES = (
    0.6180339887, -0.7071067812, 1.3247179572, -1.4142135624, 2.2360679775, -2.6457513111,
    0.4142135624, -0.3678794412, 3.1415926536, -1.1892071150, 1.7320508076, -9.2195444573,
    5.1301953611, -33.7069385210, 12.7389917381, 0.3010299957, 47.3291748123, 0.5772156649,
    101.3713612091, 2.7182818285, 1.6487212707, 0.8414709848,
)  # fmt: skip
POINTS_TRIED = len(SAMPLE_VALUES)

EQUAL, DIFFERENT, UNKNOWN = "equal", "different", "unknown"


@dataclass(frozen=True)
class Check:
    step: int  # index into method.steps; -1 is the final answer check
    ok: bool
    how: str  # "exact", "numeric", "solution sets", "row reduction", "claims", "setup", ...
    detail: str = ""


@dataclass
class Verdict:
    ok: bool
    checks: list[Check] = field(default_factory=list)

    @property
    def reason(self) -> str:
        bad = next((c for c in self.checks if not c.ok), None)
        if bad is None:
            return ""
        where = "answer" if bad.step < 0 else f"step {bad.step + 1}"
        return f"{where}: {bad.detail or bad.how}"


# -- expressions ---------------------------------------------------------------------


def basic(v: Any) -> Any:
    """Plain Python numbers -> SymPy numbers (never strings: nothing here parses text)."""
    if isinstance(v, bool):
        raise TypeError("bool is not a number")
    if isinstance(v, int):
        return sp.Integer(v)
    return v


def equivalent(a: Any, b: Any) -> tuple[str, str]:
    """(EQUAL | DIFFERENT | UNKNOWN, how)."""
    a, b = basic(a), basic(b)
    if isinstance(a, sp.MatrixBase) or isinstance(b, sp.MatrixBase):
        return _equivalent_matrices(a, b)
    if a == b:
        return EQUAL, "exact"
    if a.has(sp.oo, -sp.oo, sp.zoo, sp.nan) or b.has(sp.oo, -sp.oo, sp.zoo, sp.nan):
        return (DIFFERENT, "exact") if a.is_number and b.is_number else (UNKNOWN, "infinite")
    d = a - b
    if not d.has(sp.Integral, sp.Derivative, sp.Limit) and sp.count_ops(d) <= EXACT_OPS_LIMIT:
        try:
            if sp.cancel(sp.expand(d)) == 0:
                return EQUAL, "exact"
        except (sp.PolynomialError, TypeError, ValueError):
            pass
    return _numeric(a, b)


def _equivalent_matrices(a: Any, b: Any) -> tuple[str, str]:
    if not (isinstance(a, sp.MatrixBase) and isinstance(b, sp.MatrixBase)):
        return DIFFERENT, "shape"
    if a.shape != b.shape:
        return DIFFERENT, "shape"
    hows = set()
    for x, y in zip(a, b, strict=True):
        verdict, how = equivalent(x, y)
        if verdict != EQUAL:
            return verdict, how
        hows.add(how)
    return EQUAL, "numeric" if "numeric" in hows else "exact"


def _numeric(a: Any, b: Any) -> tuple[str, str]:
    syms = sorted(a.free_symbols | b.free_symbols, key=str)
    if not syms:
        try:
            va, vb = sp.N(a, 30), sp.N(b, 30)
        except (TypeError, ValueError, ZeroDivisionError):
            return UNKNOWN, "not a number"
        if not (va.is_number and vb.is_number) or va.has(sp.nan, sp.zoo) or vb.has(sp.nan, sp.zoo):
            return UNKNOWN, "not a number"
        scale = max(1, abs(va), abs(vb))
        return (EQUAL, "numeric") if abs(va - vb) <= REL_TOL * scale else (DIFFERENT, "numeric")
    good = 0
    n = len(SAMPLE_VALUES)
    for k in range(POINTS_TRIED):
        # Deterministic: the same check always gives the same verdict. Each symbol walks
        # the list from a different offset, so variables don't move in lockstep.
        point = {s: sp.Float(SAMPLE_VALUES[(k + 7 * j) % n], 30) for j, s in enumerate(syms)}
        va, vb = _real(a, point), _real(b, point)
        if va is None or vb is None:
            continue  # outside the real domain of one side
        if not _close(va, vb):
            return DIFFERENT, "numeric"
        good += 1
        if good >= MIN_POINTS:
            return EQUAL, "numeric"
    return UNKNOWN, "too few points in the real domain"


def _real(e: Any, point: dict[Any, Any]) -> Any:
    try:
        v = sp.N(e, 30, subs=point) if point else sp.N(e, 30)
    except (TypeError, ValueError, ZeroDivisionError, RecursionError):
        return None
    if not v.is_number or v.has(sp.nan, sp.zoo, sp.oo, -sp.oo):
        return None
    re, im = v.as_real_imag()
    if abs(im) > REL_TOL * max(1, abs(re)):
        return None
    return re


def _close(x: Any, y: Any) -> bool:
    return bool(abs(x - y) <= REL_TOL * max(1, abs(x), abs(y)))


# -- solution sets -------------------------------------------------------------------


def solutions(state: Any, var: Any, domain: Any = sp.S.Reals) -> list[Any] | None:
    """Solutions of an equation-like state (real by default), or None when SymPy can't
    list them."""
    match state:
        case SolSet(_, values):
            return list(values)
        case Disj(eqs):
            out: list[Any] = []
            for e in eqs:
                part = solutions(e, var, domain)
                if part is None:
                    return None
                out.extend(part)
            return _dedupe(out)
        case Text(_, inner):
            return solutions(inner, var, domain)
        case sp.Eq():
            expr = value(state.lhs) - value(state.rhs)
            found = sp.solveset(expr, var, domain)
            if isinstance(found, sp.FiniteSet):
                return list(found)
            if found == sp.S.EmptySet:
                return []
            return None
    return None


def _dedupe(values: list[Any]) -> list[Any]:
    out: list[Any] = []
    for v in values:
        if not any(equivalent(v, w)[0] == EQUAL for w in out):
            out.append(v)
    return out


def same_numbers(xs: list[Any], ys: list[Any]) -> bool:
    xs, ys = _dedupe(xs), _dedupe(ys)
    return len(xs) == len(ys) and all(any(equivalent(x, y)[0] == EQUAL for y in ys) for x in xs)


def subset(xs: list[Any], ys: list[Any]) -> bool:
    return all(any(equivalent(x, y)[0] == EQUAL for y in ys) for x in xs)


def satisfies(eq: Any, var: Any, v: Any) -> bool:
    lhs, rhs = value(eq.lhs).subs(var, v), value(eq.rhs).subs(var, v)
    a, b = _real(lhs, {}), _real(rhs, {})
    return a is not None and b is not None and _close(a, b)


def _same_equation(a: Any, b: Any) -> bool:
    """Cheap test: (lhs - rhs) of one is a nonzero constant times the other's."""
    if not (isinstance(a, sp.Eq) and isinstance(b, sp.Eq)):
        return False
    da = value(a.lhs) - value(a.rhs)
    db = value(b.lhs) - value(b.rhs)
    if db == 0:
        return bool(da == 0)
    try:
        ratio = sp.cancel(da / db)
    except (sp.PolynomialError, ZeroDivisionError):
        return False
    return bool(ratio.is_number and ratio != 0 and ratio.is_finite)


# -- systems -------------------------------------------------------------------------


def system_equations(state: Any, variables: list[Any]) -> list[Any] | None:
    match state:
        case Sys(eqs):
            return [value(e.lhs) - value(e.rhs) for e in eqs]
        case SysSol(values, none):
            return [sp.Integer(1)] if none else [k - value(v) for k, v in values]
        case Aug(m, split) if split == len(variables) and m.cols == split + 1:
            xs = sp.Matrix(variables)
            return list(m[:, :split] * xs - m[:, split])
    return None


def same_linear_system(a: Any, b: Any, variables: list[Any]) -> bool | None:
    """Linear systems have the same solutions iff their reduced augmented matrices match."""
    ea, eb = system_equations(a, variables), system_equations(b, variables)
    if ea is None or eb is None:
        return None
    try:
        ra, rb = _reduced(ea, variables), _reduced(eb, variables)
    except (sp.NonlinearError, ValueError):
        return None
    return bool(ra == rb)


def _reduced(exprs: list[Any], variables: list[Any]) -> Any:
    if exprs == [sp.Integer(1)]:
        return "inconsistent"
    a, b = sp.linear_eq_to_matrix(exprs, variables)
    rref = a.row_join(b).rref()[0]
    rows = [tuple(rref.row(i)) for i in range(rref.rows) if any(x != 0 for x in rref.row(i))]
    if any(all(x == 0 for x in r[:-1]) and r[-1] != 0 for r in rows):
        return "inconsistent"
    return tuple(rows)


# -- subspaces ------------------------------------------------------------------------


def same_span(a: Span, b: Span) -> bool:
    """Two lists of vectors span the same space iff stacking them adds no rank."""
    va, vb = [value(v) for v in a.vectors], [value(v) for v in b.vectors]
    if not va or not vb:
        return not va and not vb
    ma, mb = sp.Matrix.hstack(*va), sp.Matrix.hstack(*vb)
    if ma.rows != mb.rows:
        return False
    ra, rb = ma.rank(simplify=True), mb.rank(simplify=True)
    return bool(ra == rb == ma.row_join(mb).rank(simplify=True))


def same_eigenpairs(a: EigenPairs, b: EigenPairs) -> bool:
    if len(a.pairs) != len(b.pairs):
        return False
    for lam, span in a.pairs:
        match = [s for mu, s in b.pairs if equivalent(lam, mu)[0] == EQUAL]
        if len(match) != 1 or not same_span(span, match[0]):
            return False
    return True


# -- methods -------------------------------------------------------------------------


class Verifier:
    """Checks methods for one problem. ``reference`` is SymPy's own answer."""

    def __init__(self, problem: Problem, reference: Any) -> None:
        self.problem = problem
        self.reference = reference
        self._values: dict[str, Any] = {}  # nested integrals are slow to evaluate: once each

    def verify(self, method: Method) -> Verdict:
        checks: list[Check] = []
        prev = method.start
        for i, step in enumerate(method.steps):
            check = self._step(method, i, step, prev)
            checks.append(check)
            if not check.ok:
                return Verdict(False, checks)
            if step.relation != "note":
                prev = step.state
        final = self._compare(method, method.answer, self.reference, -1, "equal")
        checks.append(final)
        return Verdict(final.ok, checks)

    def _step(self, method: Method, i: int, step: Step, prev: Any) -> Check:
        for a, b in step.claims:
            verdict, how = equivalent(value(a), value(b))
            if verdict != EQUAL:
                return Check(i, False, how, f"claim {a} = {b} is {verdict}")
        if step.relation == "note":
            return Check(i, True, "claims" if step.claims else "note")
        if step.relation == "setup":
            return Check(i, True, "setup")
        return self._compare(method, prev, step.state, i, step.relation)

    def _compare(self, method: Method, a: Any, b: Any, i: int, relation: str) -> Check:
        try:
            return self._compare_unsafe(method, a, b, i, relation)
        except (TypeError, ValueError, NotImplementedError, AttributeError) as exc:
            return Check(i, False, "error", f"{type(exc).__name__}: {exc}")

    def _compare_unsafe(self, method: Method, a: Any, b: Any, i: int, relation: str) -> Check:
        kind = self.problem.kind
        if type(a) is type(b) and a == b:
            return Check(i, True, "exact")
        if isinstance(a, Span) and isinstance(b, Span):
            return Check(i, same_span(a, b), "same span")
        if isinstance(a, EigenPairs) and isinstance(b, EigenPairs):
            return Check(i, same_eigenpairs(a, b), "eigenvalues and eigenspaces")
        if relation == "row_equiv":
            ma = a.matrix if isinstance(a, Aug) else a
            mb = b.matrix if isinstance(b, Aug) else b
            ok = ma.shape == mb.shape and ma.rref()[0] == mb.rref()[0]
            return Check(i, ok, "row reduction")
        if _is_system(a) or _is_system(b) or _is_aug_system(a, b):
            variables = list(self.problem.symbols)
            same = same_linear_system(a, b, variables)
            if same is None:
                return self._nonlinear_system(a, b, i, variables)
            return Check(i, same, "solution sets")
        if _is_equation_like(a) or _is_equation_like(b):
            return self._equations(method, a, b, i, relation)
        if relation == "inner":
            if not (isinstance(a, sp.Limit) and isinstance(b, sp.Limit)):
                return Check(i, False, "inner", "inner check needs two limits")
            if a.args[1:] != b.args[1:]:
                return Check(i, False, "inner", "the limit's variable or point changed")
            verdict, how = equivalent(unwrap(a.args[0]), unwrap(b.args[0]))
            if verdict != EQUAL:
                return Check(i, False, how, f"rewritten inside is {verdict}")
        if kind == "indefinite_integral":
            da, db = self._derivative(method, a), self._derivative(method, b)
            verdict, how = equivalent(da, db)
        elif kind == "definite_integral":
            verdict, how = equivalent(_plain(a), _plain(b))
        elif kind == "double_integral":
            verdict, how = self._double(_plain(a), _plain(b))
        else:
            verdict, how = equivalent(value(a), value(b))
        return Check(i, verdict == EQUAL, how, "" if verdict == EQUAL else verdict)

    def _double(self, a: Any, b: Any) -> tuple[str, str]:
        """Two states of a double integral method.

        While the inner integral is being worked, both states sit inside the same outer
        integral: then the insides must agree as functions of the outer variable, which
        is the stronger check. Otherwise both are evaluated, nested integrals included.
        """
        if (
            isinstance(a, sp.Integral)
            and isinstance(b, sp.Integral)
            and a.limits[-1] == b.limits[-1]
            and len(a.limits[-1]) == 3
        ):
            ia, ib = _inside(a), _inside(b)
            if ia.has(sp.Integral) or ib.has(sp.Integral):
                verdict, how = _numeric_inside(ia, ib, a.limits[-1][0])
            else:
                verdict, how = equivalent(ia, ib)
            if verdict != UNKNOWN:
                return verdict, how
        va, vb = self._value(a), self._value(b)
        if va is None or vb is None:
            return UNKNOWN, "not a number"
        return (EQUAL, "numeric") if _close(va, vb) else (DIFFERENT, "numeric")

    def _value(self, e: Any) -> Any:
        key = sp.srepr(e)
        if key not in self._values:
            self._values[key] = numeric_value(e)
        return self._values[key]

    def _derivative(self, method: Method, state: Any) -> Any:
        """d/dx of a state of an indefinite-integral method, back in terms of x."""
        x = self.problem.var
        e = state
        for u, g in method.subs.items():
            du = sp.diff(g, x)

            def back(i: Any, u: Any = u, g: Any = g, du: Any = du) -> Any:
                return sp.Integral(i.function.subs(u, g) * du, x)

            e = e.replace(lambda n, u=u: isinstance(n, sp.Integral) and n.variables == (u,), back)
            e = e.subs(u, g)
        return sp.diff(e, x)

    def _equations(self, method: Method, a: Any, b: Any, i: int, relation: str) -> Check:
        var = self.problem.var if self.problem.kind == "equation" else _equation_var(a, b)
        if var is None:
            return Check(i, False, "solution sets", "no variable")
        if relation == "equal" and _same_equation(a, b):
            return Check(i, True, "exact")
        domain = sp.S.Complexes if self.problem.kind.startswith("eigen") else sp.S.Reals
        sa, sb = solutions(a, var, domain), solutions(b, var, domain)
        if sa is None or sb is None:
            return Check(i, False, "solution sets", "SymPy could not list the solutions")
        if relation == "implies":
            return Check(i, subset(sa, sb), "solution sets")
        if relation == "filter":
            start = method.start
            keep = [v for v in sa if satisfies(start, var, v)] if isinstance(start, sp.Eq) else sa
            return Check(i, same_numbers(keep, sb), "checked in the original equation")
        return Check(i, same_numbers(sa, sb), "solution sets")

    def _nonlinear_system(self, a: Any, b: Any, i: int, variables: list[Any]) -> Check:
        ea, eb = system_equations(a, variables), system_equations(b, variables)
        if ea is None or eb is None:
            return Check(i, False, "solution sets", "not a system")
        try:
            sa = sp.solve(ea, variables, dict=True)
            sb = sp.solve(eb, variables, dict=True)
        except (NotImplementedError, ValueError):
            return Check(i, False, "solution sets", "SymPy could not solve the system")
        ok = len(sa) == len(sb) and all(
            any(all(equivalent(s[v], t.get(v, v))[0] == EQUAL for v in s) for t in sb) for s in sa
        )
        return Check(i, ok, "solution sets")


def _inside(e: Any) -> Any:
    """An integral without its outermost layer: a function of the outer variable."""
    return e.function if len(e.limits) == 1 else sp.Integral(e.function, *e.limits[:-1])


NESTED_DPS = 20


def numeric_value(e: Any, env: dict[Any, Any] | None = None) -> Any:
    """``e`` as a real Float, integrals (nested ones included) done by mpmath quadrature;
    SymPy's evalf leaves multi-variable integrals unevaluated and is very slow on an
    integral that contains another. ``env`` gives values for free symbols. None if the
    result isn't a real number."""
    import mpmath  # type: ignore[import-untyped]  # noqa: PLC0415 - only double integrals need it

    compiled: dict[tuple[Any, tuple[Any, ...]], Any] = {}

    def ev(expr: Any, point: dict[Any, Any]) -> Any:
        if isinstance(expr, sp.Integral):
            lim = expr.limits[-1]
            if len(lim) != 3:
                raise ValueError("an indefinite layer")
            v, lo, hi = lim
            inner = _inside(expr)
            a, b = ev(lo, point), ev(hi, point)
            return mpmath.quad(lambda t: ev(inner, {**point, v: t}), [a, b])
        found = expr.atoms(sp.Integral)
        outer = [n for n in found if not any(m != n and m.has(n) for m in found)]
        dummies = [sp.Dummy() for _ in outer]
        body = expr.xreplace(dict(zip(outer, dummies, strict=True))) if outer else expr
        syms = tuple(sorted(point, key=str))
        key = (body, syms + tuple(dummies))
        if key not in compiled:
            compiled[key] = sp.lambdify(syms + tuple(dummies), body, "mpmath")
        args = [point[x] for x in syms] + [ev(n, point) for n in outer]
        return compiled[key](*args)

    start = {k: mpmath.mpf(str(sp.N(v, NESTED_DPS))) for k, v in (env or {}).items()}
    try:
        with mpmath.workdps(NESTED_DPS):
            got = mpmath.mpmathify(ev(basic(e), start))
    except (TypeError, ValueError, ZeroDivisionError, OverflowError, NameError):
        return None
    if not mpmath.isfinite(got) or abs(mpmath.im(got)) > 1e-12 * max(1, abs(got)):
        return None
    return sp.Float(mpmath.re(got), NESTED_DPS)


def _numeric_inside(a: Any, b: Any, var: Any) -> tuple[str, str]:
    """``_numeric`` for expressions with integrals in them, in one variable."""
    if (a.free_symbols | b.free_symbols) - {var}:
        return UNKNOWN, "other free symbols"
    good = 0
    for x in SAMPLE_VALUES:
        point = {var: sp.Float(x, NESTED_DPS)}
        va, vb = numeric_value(a, point), numeric_value(b, point)
        if va is None or vb is None:
            continue
        if not _close(va, vb):
            return DIFFERENT, "numeric"
        good += 1
        if good >= MIN_POINTS:
            return EQUAL, "numeric"
    return UNKNOWN, "too few points in the real domain"


def _plain(state: Any) -> Any:
    return unwrap(basic(state))


def _is_system(s: Any) -> bool:
    return isinstance(s, (Sys, SysSol))


def _is_aug_system(a: Any, b: Any) -> bool:
    return (_is_system(a) and isinstance(b, Aug)) or (isinstance(a, Aug) and _is_system(b))


def _is_equation_like(s: Any) -> bool:
    return isinstance(s, (sp.Eq, Disj, SolSet)) or (
        isinstance(s, Text) and _is_equation_like(s.value)
    )


def _equation_var(a: Any, b: Any) -> Any:
    for s in (a, b):
        if isinstance(s, SolSet):
            return s.var
    free: set[Any] = set()
    for s in (a, b):
        for e in s.eqs if isinstance(s, Disj) else (s,):
            if isinstance(e, sp.Eq):
                free |= value(e.lhs - e.rhs).free_symbols
    return next(iter(free)) if len(free) == 1 else None

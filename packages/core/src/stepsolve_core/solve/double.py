"""Double integral methods: iterated integration, swapping the order, polar coordinates,
and splitting a separable integrand over a rectangle.

The problem object is ``Integral(f, (inner, c, d), (outer, a, b))``. Each layer is done
with the single-variable builders from ``integrals`` (basic rules, u-substitution, by
parts, ...), so a double integral gets the same step-by-step detail as a single one.
While the inner layer is worked, every state is wrapped back in the outer integral, so
each step is still a statement about the whole double integral and the verifier can
check it against the step before.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import sympy as sp

from stepsolve_core.solve import integrals as single
from stepsolve_core.solve.calculus import Unsupported, simplest
from stepsolve_core.solve.model import Method, Problem, Step
from stepsolve_core.solve.render import latex

R = sp.Symbol("r", real=True)
THETA = single.THETA

# Tried in this order for each layer; the first that produces a chain is used.
LAYER_BUILDERS: tuple[tuple[str, Callable[..., Any]], ...] = (
    ("basic", single.basic),
    ("u_substitution", single.u_substitution),
    ("by_parts", single.by_parts),
    ("partial_fractions", single.partial_fractions),
    ("trig_identities", single.trig_identities),
    ("trig_substitution", single.trig_substitution),
)

# Points strictly inside an interval, as fractions of its length, for numeric tests.
INTERIOR = (
    sp.Rational(1, 7),
    sp.Rational(1, 3),
    sp.Rational(1, 2),
    sp.Rational(5, 7),
    sp.Rational(9, 10),
)


def parts(obj: Any) -> tuple[Any, tuple[Any, Any, Any], tuple[Any, Any, Any]]:
    """(integrand, (inner, c, d), (outer, a, b)) of a double integral."""
    if not isinstance(obj, sp.Integral) or len(obj.limits) != 2:
        raise Unsupported("not a double integral")
    inner, outer = obj.limits
    if len(inner) != 3 or len(outer) != 3:
        raise Unsupported("both integrals need bounds")
    return obj.function, tuple(inner), tuple(outer)


# -- one layer -----------------------------------------------------------------------


def layer(
    f: Any, v: Any, lo: Any, hi: Any, symbols: tuple[Any, ...]
) -> tuple[list[Step], Any, str]:
    """Steps for ``∫_lo^hi f dv`` (other symbols are constants), its value, and the
    technique's name."""
    if f == 0:
        return (
            [Step("Integrand is zero", "The integral of 0 is 0.", sp.Integer(0))],
            sp.Integer(0),
            "basic rules",
        )
    for builder_id, builder in LAYER_BUILDERS:
        try:
            found = builder(f, v, symbols)
        except (Unsupported, ArithmeticError, NotImplementedError, TypeError, ValueError):
            continue
        chain = found[0] if isinstance(found, list) and found else found
        if not chain or not chain.steps:
            continue
        try:
            steps, total = single._definite(chain, v, lo, hi)
        except (Unsupported, ArithmeticError, TypeError, ValueError):
            continue
        return steps, total, single.INFO[builder_id][0].lower()
    raise Unsupported(f"no method for the integral of {f} in {v}")


def iterated_steps(obj: Any, symbols: tuple[Any, ...]) -> tuple[list[Step], Any]:
    """Inner integral (wrapped in the outer one), then the outer integral."""
    f, (v, c, d), outer = parts(obj)
    u = outer[0]
    inner_steps, g, how = layer(f, v, c, d, symbols + (v, u))
    steps = [
        Step(
            "Inner integral first",
            rf"Hold ${latex(u)}$ constant and integrate in ${latex(v)}$ ({how}).",
            relation="note",
            note=latex(sp.Integral(f, (v, c, d))),
        )
    ]
    for s in inner_steps:
        if s.relation == "note":
            steps.append(s)
        else:
            steps.append(
                Step(s.rule, s.why, sp.Integral(s.state, outer), s.relation, s.note, s.claims)
            )
    _, a, b = outer
    outer_steps, total, how = layer(g, u, a, b, symbols + (v, u))
    steps.append(
        Step(
            "Then the outer integral",
            rf"What's left is an ordinary integral in ${latex(u)}$ ({how}).",
            relation="note",
            note=latex(sp.Integral(g, (u, a, b))),
        )
    )
    steps.extend(outer_steps)
    return steps, total


# -- swapping the order --------------------------------------------------------------


def _num(e: Any) -> float | None:
    try:
        z = complex(sp.N(e, 20))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return z.real if abs(z.imag) < 1e-12 else None


def _samples(lo: Any, hi: Any) -> list[Any]:
    return [lo + t * (hi - lo) for t in INTERIOR]


def _monotone(g: Any, u: Any, a: Any, b: Any) -> int:
    """+1 increasing, -1 decreasing, 0 constant on (a, b); Unsupported otherwise."""
    if not g.has(u):
        return 0
    signs = {(_num(sp.diff(g, u).subs(u, s)) or 0.0) > 0 for s in _samples(a, b)}
    if len(signs) != 1:
        raise Unsupported("a bound is not monotone, so the region would split")
    return 1 if signs.pop() else -1


def _inverse(g: Any, u: Any, v: Any, a: Any, b: Any, vlo: Any, vhi: Any) -> Any:
    """u as a function of v on the curve v = g(u), for u in [a, b]."""
    try:
        roots = sp.solve(sp.Eq(v, g), u)
    except NotImplementedError as exc:
        raise Unsupported("can't solve a bound for the other variable") from exc
    for r in roots:
        ok = True
        for s in _samples(vlo, vhi):
            ru = _num(r.subs(v, s))
            back = None if ru is None else _num(g.subs(u, ru) - s)
            if ru is None or back is None or abs(back) > 1e-9:
                ok = False
                break
            if not (_num(a) - 1e-9 <= ru <= _num(b) + 1e-9):  # type: ignore[operator]
                ok = False
                break
        if ok:
            return simplest(r)
    raise Unsupported("no inverse of a bound on this region")


def _binding(cands: list[Any], v: Any, vlo: Any, vhi: Any, pick_max: bool) -> Any:
    """The candidate that is the max (or min) all along (vlo, vhi), if one is."""
    for c in cands:
        if all(
            all(
                (lambda x, y: x >= y - 1e-9 if pick_max else x <= y + 1e-9)(
                    _num(c.subs(v, s)) or 0.0, _num(o.subs(v, s)) or 0.0
                )
                for o in cands
            )
            for s in _samples(vlo, vhi)
        ):
            return c
    raise Unsupported("the region splits into two pieces in the other order")


def swapped(obj: Any) -> tuple[Any, str, str]:
    """The same integral in the other order, and the two region descriptions in LaTeX."""
    f, (v, c, d), (u, a, b) = parts(obj)
    if c.has(v) or d.has(v) or a.has(u, v) or b.has(u, v):
        raise Unsupported("bounds must use only the outer variable")
    m1, m2 = _monotone(c, u, a, b), _monotone(d, u, a, b)
    ends = [c.subs(u, a), c.subs(u, b), d.subs(u, a), d.subs(u, b)]
    vals = [_num(e) for e in ends]
    if any(x is None for x in vals):
        raise Unsupported("bounds aren't real on this interval")
    vlo = ends[min(range(4), key=lambda i: vals[i])]  # type: ignore[arg-type,return-value]
    vhi = ends[max(range(4), key=lambda i: vals[i])]  # type: ignore[arg-type,return-value]
    vlo, vhi = simplest(vlo), simplest(vhi)
    lows, highs = [a], [b]
    # v <= d(u): increasing d means u >= d^-1(v); decreasing means u <= d^-1(v).
    if m2:
        (lows if m2 > 0 else highs).append(_inverse(d, u, v, a, b, vlo, vhi))
    # v >= c(u): increasing c means u <= c^-1(v); decreasing means u >= c^-1(v).
    if m1:
        (highs if m1 > 0 else lows).append(_inverse(c, u, v, a, b, vlo, vhi))
    lo = _binding(lows, v, vlo, vhi, pick_max=True)
    hi = _binding(highs, v, vlo, vhi, pick_max=False)
    new = sp.Integral(f, (u, lo, hi), (v, vlo, vhi))
    before = (
        rf"{latex(a)} \le {latex(u)} \le {latex(b)},\quad {latex(c)} \le {latex(v)} \le {latex(d)}"
    )
    after = (
        rf"{latex(vlo)} \le {latex(v)} \le {latex(vhi)},\quad "
        rf"{latex(lo)} \le {latex(u)} \le {latex(hi)}"
    )
    return new, before, after


# -- polar ---------------------------------------------------------------------------

QUADRANT_RANGES: dict[frozenset[int], tuple[Any, Any]] = {
    frozenset({1, 2, 3, 4}): (sp.Integer(0), 2 * sp.pi),
    frozenset({1, 2}): (sp.Integer(0), sp.pi),
    frozenset({3, 4}): (sp.pi, 2 * sp.pi),
    frozenset({1, 4}): (-sp.pi / 2, sp.pi / 2),
    frozenset({2, 3}): (sp.pi / 2, 3 * sp.pi / 2),
    frozenset({1}): (sp.Integer(0), sp.pi / 2),
    frozenset({2}): (sp.pi / 2, sp.pi),
    frozenset({3}): (sp.pi, 3 * sp.pi / 2),
    frozenset({4}): (3 * sp.pi / 2, 2 * sp.pi),
}


def to_polar(obj: Any) -> tuple[Any, Any, Any, Any]:
    """(polar integral, radius, horizontal symbol, vertical symbol) for a disk region."""
    f, (v, c, d), (u, a, b) = parts(obj)
    radius_sq = None
    for g in (c, d):
        if g == 0:
            continue
        r2 = simplest(g**2 + u**2)
        if r2.has(u, v) or (radius_sq is not None and sp.simplify(r2 - radius_sq) != 0):
            raise Unsupported("the region isn't part of a disk")
        radius_sq = r2
    if radius_sq is None or not (radius_sq.is_positive):
        raise Unsupported("the region isn't part of a disk")
    rad = sp.sqrt(radius_sq)
    for e in (a, b):
        if sp.simplify(e) not in (0, rad, -rad):
            raise Unsupported("the outer bounds don't match the circle")
    names = {u.name: u, v.name: v}
    horiz = names.get("x", u)
    vert = v if horiz == u else u

    def inside(h: Any, w: Any) -> bool:
        point = {horiz: h, vert: w}
        uu, vv = point[u], point[v]
        lo, hi = _num(c.subs(u, uu)), _num(d.subs(u, uu))
        aa, bb = _num(a), _num(b)
        if None in (lo, hi, aa, bb):
            return False
        return bool(aa <= _num(uu) <= bb and lo <= _num(vv) <= hi)  # type: ignore[operator]

    covered = set()
    for q in range(1, 5):
        ang = (2 * q - 1) * sp.pi / 4
        if inside(rad / 2 * sp.cos(ang), rad / 2 * sp.sin(ang)):
            covered.add(q)
    rng = QUADRANT_RANGES.get(frozenset(covered))
    if rng is None:
        raise Unsupported("the region isn't a standard sector")
    integrand = sp.trigsimp(
        sp.expand(
            f.subs({horiz: R * sp.cos(THETA), vert: R * sp.sin(THETA)}, simultaneous=True) * R
        )
    )
    integrand = simplest(sp.factor_terms(integrand))
    return sp.Integral(integrand, (R, 0, rad), (THETA, *rng)), rad, horiz, vert


# -- methods -------------------------------------------------------------------------


def iterated(p: Problem) -> Method:
    f, (v, _, _), (u, _, _) = parts(p.obj)
    steps, total = iterated_steps(p.obj, p.symbols)
    return Method(
        "iterated",
        rf"Inside out: $d{latex(v)}$, then $d{latex(u)}$",
        "Any double integral whose inner integral can be done as written.",
        p.obj,
        steps,
        total,
    )


def swap_order(p: Problem) -> Method:
    _, (v, _, _), (u, _, _) = parts(p.obj)
    new, before, after = swapped(p.obj)
    steps = [
        Step(
            "Describe the region", "Read the region off the bounds.", relation="note", note=before
        ),
        Step(
            "Read it the other way",
            rf"The same region, with ${latex(u)}$ inside and ${latex(v)}$ outside.",
            relation="note",
            note=after,
        ),
        Step(
            "Swap the order",
            "Fubini's theorem: same region, same integrand, so the same value.",
            new,
        ),
    ]
    more, total = iterated_steps(new, p.symbols)
    steps.extend(more)
    return Method(
        "swap_order",
        rf"Swap the order: $d{latex(u)}$, then $d{latex(v)}$",
        "When the inner integral is hard or impossible as written, like $e^{y^2}$.",
        p.obj,
        steps,
        total,
    )


def polar(p: Problem) -> Method:
    new, rad, h, w = to_polar(p.obj)
    ((_, _, _), (_, t0, t1)) = new.limits
    steps = [
        Step(
            "Describe the region",
            "The bounds trace a circle, so the region is a disk or part of one.",
            relation="note",
            note=rf"{latex(h)}^2 + {latex(w)}^2 \le {latex(rad**2)},\quad "
            rf"{latex(t0)} \le \theta \le {latex(t1)}",
        ),
        Step(
            "Polar coordinates",
            r"Substitute and include the extra factor $r$ from the area element.",
            relation="note",
            note=rf"{latex(h)} = r\cos\theta,\ {latex(w)} = r\sin\theta,\ dA = r\,dr\,d\theta",
            claims=(
                (
                    (h**2 + w**2).subs(
                        {h: R * sp.cos(THETA), w: R * sp.sin(THETA)}, simultaneous=True
                    ),
                    R**2,
                ),
            ),
        ),
        Step("Switch to polar", r"Same region and integrand, written in $r$ and $\theta$.", new),
    ]
    more, total = iterated_steps(new, p.symbols + (R, THETA))
    steps.extend(more)
    return Method(
        "polar",
        "Polar coordinates",
        r"A disk or part of one, especially with $x^2 + y^2$ in the integrand.",
        p.obj,
        steps,
        total,
    )


def product(p: Problem) -> Method:
    f, (v, c, d), (u, a, b) = parts(p.obj)
    if any(e.has(u, v) for e in (a, b, c, d)):
        raise Unsupported("the region isn't a rectangle")
    sep = sp.separatevars(f, [u, v], dict=True)
    if not sep or not sep[u].has(u) or not sep[v].has(v):
        raise Unsupported("the integrand doesn't split into a function of each variable")
    k, fu, fv = sep["coeff"], sep[u], sep[v]
    Iu, Iv = sp.Integral(fu, (u, a, b)), sp.Integral(fv, (v, c, d))
    steps = [
        Step(
            "Split into a product",
            "On a rectangle, a product of a function of each variable splits into two integrals.",
            k * Iu * Iv,
        )
    ]
    su, vu, _ = layer(fu, u, a, b, p.symbols)
    for s in su:
        steps.append(
            s
            if s.relation == "note"
            else Step(s.rule, s.why, k * s.state * Iv, s.relation, s.note, s.claims)
        )
    sv, vv, _ = layer(fv, v, c, d, p.symbols)
    for s in sv:
        steps.append(
            s
            if s.relation == "note"
            else Step(s.rule, s.why, k * vu * s.state, s.relation, s.note, s.claims)
        )
    total = simplest(k * vu * vv)
    steps.append(Step("Multiply", "Multiply the two results.", total))
    return Method(
        "product",
        "Split into a product",
        "A rectangle, and an integrand like $f(x)\\,g(y)$.",
        p.obj,
        steps,
        total,
    )


METHODS = [iterated, swap_order, polar, product]

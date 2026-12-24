"""Limit methods: direct substitution, factor and cancel, multiply by the conjugate,
L'Hôpital's rule, divide by the highest power (limits at infinity), Taylor series.

Rewrites of the inside use the ``inner`` relation, so the verifier checks that the new
inside is the same function (away from the point), not just that the limits agree.
Rules that change the function (L'Hôpital, series) state their preconditions as claims,
which are checked too.
"""

from __future__ import annotations

from typing import Any

import sympy as sp

from stepsolve_core.solve.calculus import D, Unsupported, simplest
from stepsolve_core.solve.model import Frac, Method, Problem, Step
from stepsolve_core.solve.render import latex

MAX_LHOPITAL = 3


def _parts(p: Problem) -> tuple[Any, Any, Any, str]:
    f, x, a, side = p.obj.args
    return f, x, a, str(side)


def _lim(p: Problem, f: Any) -> Any:
    _, x, a, side = _parts(p)
    return sp.Limit(f, x, a, dir=side)


def _frac(n: Any, d: Any) -> Any:
    """n/d shown as one fraction, without SymPy cancelling anything."""
    return n if d == 1 else Frac(n, d)


def _substitute(p: Problem, f: Any) -> Step | None:
    _, x, a, _ = _parts(p)
    if a.has(sp.oo, -sp.oo):
        return None
    v = f.subs(x, a)
    if v.has(sp.nan, sp.zoo) or not v.is_finite:
        return None
    return Step(
        "Substitute",
        f"The function is continuous at {latex(a)}, so plug it in.",
        simplest(v),
    )


def direct_substitution(p: Problem) -> Method | None:
    f, x, a, _ = _parts(p)
    step = _substitute(p, f)
    if step is None:
        return None
    return Method(
        "direct_substitution",
        "Direct substitution",
        "The function is defined and continuous at the point.",
        p.obj,
        [step],
        step.state,
    )


def _zero_over_zero(f: Any, x: Any, a: Any) -> tuple[Any, Any] | None:
    n, d = sp.fraction(sp.together(f))
    if a.has(sp.oo, -sp.oo):
        return None
    if sp.simplify(n.subs(x, a)) == 0 and sp.simplify(d.subs(x, a)) == 0:
        return n, d
    return None


def factor_cancel(p: Problem) -> Method | None:
    f, x, a, _ = _parts(p)
    if not f.is_rational_function(x):
        return None
    nd = _zero_over_zero(f, x, a)
    if nd is None:
        return None
    n, d = nd
    fn, fd = sp.factor(n), sp.factor(d)
    cancelled = sp.cancel(f)
    steps = [
        Step(
            "Factor",
            rf"Plugging in gives $\frac{{0}}{{0}}$, so $(x - {latex(a)})$ is a factor of both.",
            _lim(p, _frac(fn, fd)),
            relation="inner",
        ),
        Step(
            "Cancel",
            "Cancel the common factor; it is never zero as x approaches the point.",
            _lim(p, sp.factor(cancelled)),
            relation="inner",
        ),
    ]
    last = _substitute(p, cancelled)
    if last is None:
        return None
    steps.append(last)
    return Method(
        "factor_cancel",
        "Factor and cancel",
        r"A fraction of polynomials that gives $\frac{0}{0}$.",
        p.obj,
        steps,
        last.state,
    )


def _has_sqrt(e: Any) -> bool:
    return any(n.is_Pow and n.exp == sp.Rational(1, 2) for n in sp.preorder_traversal(e))


def conjugate(p: Problem) -> Method | None:
    f, x, a, _ = _parts(p)
    if not _has_sqrt(f) or _zero_over_zero(f, x, a) is None:
        return None
    n, d = sp.fraction(sp.together(f))
    on_top = _has_sqrt(n)
    target = n if on_top else d
    terms = sp.Add.make_args(target)
    if len(terms) != 2:
        return None
    root, other = sorted(terms, key=lambda t: not _has_sqrt(t))
    conj = root - other  # √x − 2 -> √x + 2
    times = sp.Mul(n, conj, evaluate=False), sp.Mul(d, conj, evaluate=False)
    new_n, new_d = sp.expand(n * conj), sp.expand(d * conj)
    shown = (new_n, times[1]) if on_top else (times[0], new_d)
    steps = [
        Step(
            "Multiply by the conjugate",
            r"Multiply top and bottom by the conjugate: $(a + b)(a - b) = a^2 - b^2$ "
            "clears the square root.",
            _lim(p, _frac(*times)),
            relation="inner",
        ),
        Step(
            "Multiply out", "Expand the conjugate pair.", _lim(p, _frac(*shown)), relation="inner"
        ),
    ]
    # SymPy doesn't know x = (√x)², so cancel the expanded side against the other one.
    cancelled = sp.cancel(new_n / d) / conj if on_top else sp.cancel(n / new_d) * conj
    steps.append(
        Step("Cancel", "Cancel the factor that made it 0/0.", _lim(p, cancelled), relation="inner")
    )
    last = _substitute(p, cancelled)
    if last is None:
        return None
    steps.append(last)
    return Method(
        "conjugate",
        "Multiply by the conjugate",
        r"A square root in a sum, giving $\frac{0}{0}$.",
        p.obj,
        steps,
        last.state,
    )


def lhopital(p: Problem) -> Method | None:
    f, x, a, side = _parts(p)
    n, d = sp.fraction(sp.together(f))
    steps: list[Step] = []
    if not d.has(x):
        rewritten = _zero_times_infinity(f, x, a, side)
        if rewritten is None:
            return None
        n, d = rewritten
        steps.append(
            Step(
                "Rewrite as a fraction",
                r"A $0 \cdot \infty$ form: write $f \cdot g$ as $\frac{g}{1/f}$ to get "
                r"$\frac{\infty}{\infty}$.",
                _lim(p, Frac(n, d)),
                relation="inner",
            )
        )
    for _ in range(MAX_LHOPITAL):
        ln, ld = sp.limit(n, x, a, dir=side), sp.limit(d, x, a, dir=side)
        if ln == 0 and ld == 0:
            form = r"\frac{0}{0}"
        elif ln.is_infinite and ld.is_infinite:
            form = r"\frac{\infty}{\infty}"
        else:
            break
        dn, dd = sp.diff(n, x), sp.diff(d, x)
        steps.append(
            Step(
                "Check the form",
                "L'Hôpital's rule needs the top and bottom to both go to 0 or both to ±∞.",
                relation="note",
                note=rf"{latex(sp.Limit(n, x, a, dir=side))} = {latex(ln)},\quad "
                rf"{latex(sp.Limit(d, x, a, dir=side))} = {latex(ld)}\quad\Rightarrow\quad {form}",
                claims=((sp.Limit(n, x, a, dir=side), ln), (sp.Limit(d, x, a, dir=side), ld)),
            )
        )
        steps.append(
            Step(
                "L'Hôpital's rule",
                r"$\lim \frac{f}{g} = \lim \frac{f'}{g'}$ for these forms.",
                _lim(p, _frac(dn, dd)),
                claims=((D(n, x), dn), (D(d, x), dd)),
            )
        )
        n, d = sp.fraction(sp.together(sp.cancel(dn / dd)))
    if not steps:
        return None
    g = simplest(n / d)
    if g != n / d:
        steps.append(
            Step("Simplify", "Tidy before taking the limit.", _lim(p, g), relation="inner")
        )
    last = _substitute(p, g)
    if last is None:
        val = sp.limit(g, x, a, dir=side)
        if not val.is_finite and not val.is_infinite:
            return None
        last = Step("Take the limit", "Nothing is indeterminate any more.", val)
    steps.append(last)
    return Method(
        "lhopital",
        "L'Hôpital's rule",
        r"$\frac{0}{0}$ or $\frac{\infty}{\infty}$ with functions that are easy to differentiate.",
        p.obj,
        steps,
        last.state,
    )


def _zero_times_infinity(f: Any, x: Any, a: Any, side: str) -> tuple[Any, Any] | None:
    if not f.is_Mul:
        return None
    c, rest = f.as_independent(x, as_Add=False)
    factors = sp.Mul.make_args(rest)
    if len(factors) != 2:
        return None
    for g, h in (factors, factors[::-1]):
        lg, lh = sp.limit(g, x, a, dir=side), sp.limit(h, x, a, dir=side)
        if lg == 0 and lh.is_infinite:
            return c * h, 1 / g
    return None


def highest_power(p: Problem) -> Method | None:
    f, x, a, side = _parts(p)
    if a not in (sp.oo, -sp.oo):
        return None
    n, d = sp.fraction(sp.together(f))
    try:
        k = sp.degree(d, x) if d.is_polynomial(x) else None
    except sp.PolynomialError:
        k = None
    if not k or not (n.is_polynomial(x) or _has_sqrt(n)):
        return None
    xk = x**k
    over = _frac(Frac(n, xk), Frac(d, xk))
    split_n, split_d = sp.expand(n / xk), sp.expand(d / xk)
    steps = [
        Step(
            "Divide by the highest power",
            rf"Divide top and bottom by ${latex(xk)}$, the highest power in the bottom.",
            _lim(p, over),
            relation="inner",
        ),
        Step(
            "Split the fractions",
            "Each term is now a constant or a power of x in the bottom.",
            _lim(p, _frac(split_n, split_d)),
            relation="inner",
        ),
    ]
    vn = sp.limit(split_n, x, a)
    vd = sp.limit(split_d, x, a)
    if vd == 0 or not vd.is_finite:
        return None
    val = simplest(vn / vd)
    steps.append(
        Step(
            "Let x → ∞",
            r"Every $\frac{c}{x^m}$ term goes to 0.",
            val,
            note=rf"\text{{top}} \to {latex(vn)},\quad \text{{bottom}} \to {latex(vd)}",
        )
    )
    return Method(
        "highest_power",
        "Divide by the highest power",
        "A limit at ±∞ of a fraction of polynomials (or roots of them).",
        p.obj,
        steps,
        val,
    )


def taylor_series(p: Problem) -> Method | None:
    f, x, a, side = _parts(p)
    if a.has(sp.oo, -sp.oo) or f.is_rational_function(x):
        return None
    nd = _zero_over_zero(f, x, a)
    if nd is None:
        return None
    n, d = nd
    lead_n, kn = _leading(n, x, a)
    lead_d, kd = _leading(d, x, a)
    if lead_n is None or lead_d is None:
        return None
    steps = [
        Step(
            "Taylor series",
            "Near the point, each side behaves like the first nonzero term of its series.",
            _lim(p, _frac(lead_n, lead_d)),
            note=rf"{latex(n)} = {latex(lead_n)} + \dots,\quad "
            rf"{latex(d)} = {latex(lead_d)} + \dots",
            claims=(
                (sp.Limit(n / lead_n, x, a, dir=side), sp.Integer(1)),
                (sp.Limit(d / lead_d, x, a, dir=side), sp.Integer(1)),
            ),
        )
    ]
    ratio = sp.cancel(lead_n / lead_d)
    if ratio.has(x) and kn == kd:
        return None
    steps.append(Step("Cancel", "The powers of x cancel.", _lim(p, ratio), relation="inner"))
    last = _substitute(p, ratio)
    if last is None:
        return None
    steps.append(last)
    return Method(
        "taylor_series",
        "Taylor series",
        r"$\frac{0}{0}$ with sin, cos, eˣ or ln near the point.",
        p.obj,
        steps,
        last.state,
    )


def _leading(e: Any, x: Any, a: Any) -> tuple[Any, Any] | tuple[None, int]:
    """First nonzero term of the series of e around x = a, and its power of (x - a)."""
    t = sp.Dummy("t")
    try:
        s = sp.series(e.subs(x, a + t), t, 0, 6).removeO()
    except (ValueError, NotImplementedError, sp.PoleError):
        return None, 0
    if s == 0:
        return None, 0
    terms = [term.as_coeff_exponent(t) for term in sp.Add.make_args(sp.expand(s))]
    coeff, k = min(terms, key=lambda ck: ck[1])
    return coeff * (x - a) ** k, k


METHODS = [direct_substitution, factor_cancel, conjugate, lhopital, highest_power, taylor_series]

__all__ = ["METHODS", "Unsupported"]

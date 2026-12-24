"""Shared calculus machinery: a derivative engine that shows its work, and a small
table of standard integrals.

The derivative engine rewrites a state one layer at a time: each ``d/dx`` node is
replaced by the rule that applies to its outermost operation, leaving ``d/dx`` of the
pieces for the next step. Every intermediate state is a real SymPy expression (with
unevaluated ``Derivative`` nodes), so the verifier can check each one by evaluating it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import sympy as sp

from stepsolve_core.solve.model import Step

D = sp.Derivative
MAX_LAYERS = 25

RULE_WHY = {
    "Constant rule": "The derivative of a constant is 0.",
    "Power rule": r"Bring the exponent down and lower it by one: $\frac{d}{dx}x^n = n x^{n-1}$.",
    "Sum rule": "The derivative of a sum is the sum of the derivatives.",
    "Constant multiple rule": "Constant factors come out of the derivative.",
    "Product rule": r"$(fg)' = f'g + fg'$.",
    "Quotient rule": r"$\left(\frac{f}{g}\right)' = \frac{f'g - fg'}{g^2}$.",
    "Chain rule": "Differentiate the outside function, keep the inside, and multiply by the "
    "derivative of the inside.",
    "Exponential rule": r"$\frac{d}{dx}e^x = e^x$ and $\frac{d}{dx}a^x = a^x \ln a$.",
    "Log rule": r"$\frac{d}{dx}\ln |x| = \frac{1}{x}$.",
    "Trig derivative": r"Standard derivatives such as $\frac{d}{dx}\sin x = \cos x$.",
    "Inverse trig derivative": r"Standard derivatives such as "
    r"$\frac{d}{dx}\arctan x = \frac{1}{1+x^2}$.",
    "Hyperbolic derivative": r"$\frac{d}{dx}\sinh x = \cosh x$ and "
    r"$\frac{d}{dx}\cosh x = \sinh x$.",
    "Absolute value rule": r"$\frac{d}{dx}|x| = \frac{x}{|x|}$ for $x \ne 0$.",
    "Rewrite as exponential": r"A variable in both the base and the exponent: "
    r"$f^g = e^{g \ln f}$.",
}


class Unsupported(Exception):
    """This method can't handle the problem (it's not an error, just not applicable)."""


@dataclass(frozen=True)
class DiffStyle:
    quotient: bool = True  # use the quotient rule on fractions (else product + chain rule)


def _outer_table(f: Any, g: Any) -> tuple[str, Any] | None:
    """Derivative of f = F(g) with respect to g, and which rule that is."""
    table: dict[type, tuple[str, Callable[[Any], Any]]] = {
        sp.sin: ("Trig derivative", sp.cos),
        sp.cos: ("Trig derivative", lambda g: -sp.sin(g)),
        sp.tan: ("Trig derivative", lambda g: sp.sec(g) ** 2),
        sp.sec: ("Trig derivative", lambda g: sp.sec(g) * sp.tan(g)),
        sp.csc: ("Trig derivative", lambda g: -sp.csc(g) * sp.cot(g)),
        sp.cot: ("Trig derivative", lambda g: -(sp.csc(g) ** 2)),
        sp.asin: ("Inverse trig derivative", lambda g: 1 / sp.sqrt(1 - g**2)),
        sp.acos: ("Inverse trig derivative", lambda g: -1 / sp.sqrt(1 - g**2)),
        sp.atan: ("Inverse trig derivative", lambda g: 1 / (1 + g**2)),
        sp.acot: ("Inverse trig derivative", lambda g: -1 / (1 + g**2)),
        sp.asec: ("Inverse trig derivative", lambda g: 1 / (sp.Abs(g) * sp.sqrt(g**2 - 1))),
        sp.acsc: ("Inverse trig derivative", lambda g: -1 / (sp.Abs(g) * sp.sqrt(g**2 - 1))),
        sp.sinh: ("Hyperbolic derivative", sp.cosh),
        sp.cosh: ("Hyperbolic derivative", sp.sinh),
        sp.tanh: ("Hyperbolic derivative", lambda g: 1 - sp.tanh(g) ** 2),
        sp.exp: ("Exponential rule", sp.exp),
        sp.log: ("Log rule", lambda g: 1 / g),
        sp.Abs: ("Absolute value rule", lambda g: g / sp.Abs(g)),
    }
    entry = table.get(type(f))
    if entry is None:
        return None
    rule, deriv = entry
    return rule, deriv(g)


def apply_rule(f: Any, x: Any, style: DiffStyle) -> tuple[str, Any]:
    """One layer: (rule name, d/dx f written with d/dx of f's pieces left unevaluated)."""
    if not f.has(x):
        return "Constant rule", sp.Integer(0)
    if f == x:
        return "Power rule", sp.Integer(1)
    if f.is_Add:
        return "Sum rule", sp.Add(*[D(t, x) for t in f.args])
    if f.is_Mul:
        c, rest = f.as_independent(x, as_Add=False)
        if c != 1:
            return "Constant multiple rule", c * D(rest, x)
        num, den = sp.fraction(f)
        if style.quotient and num.has(x) and den.has(x):
            return "Quotient rule", (D(num, x) * den - num * D(den, x)) / den**2
        first, *others = f.args
        second = sp.Mul(*others)
        return "Product rule", D(first, x) * second + first * D(second, x)
    if f.is_Pow:
        base, exp = f.as_base_exp()
        if not exp.has(x):
            if base == x:
                return "Power rule", exp * x ** (exp - 1)
            return "Chain rule", exp * base ** (exp - 1) * D(base, x)
        if not base.has(x):
            rule = "Exponential rule" if exp == x else "Chain rule"
            return rule, f * sp.log(base) * D(exp, x)
        return "Rewrite as exponential", D(sp.exp(exp * sp.log(base)), x)
    if isinstance(f, sp.log) and isinstance(f.args[0], sp.Abs):
        g = f.args[0].args[0]
        return ("Log rule", 1 / g) if g == x else ("Chain rule", D(g, x) / g)
    if len(f.args) == 1:
        g = f.args[0]
        found = _outer_table(f, g)
        if found is not None:
            rule, outer = found
            if g == x:
                return rule, outer
            return "Chain rule", outer * D(g, x)
    raise Unsupported(f"no derivative rule for {type(f).__name__}")


def _rules_name(rules: list[str]) -> str:
    seen: list[str] = []
    for r in rules:
        if r not in seen and r != "Constant rule":
            seen.append(r)
    if not seen:
        return "Constant rule"
    if len(seen) > 3:
        return ", ".join(seen[:3]) + ", …"
    return " + ".join(seen) if len(seen) > 1 else seen[0]


def _rules_why(rules: list[str]) -> str:
    main = [r for r in dict.fromkeys(rules) if r != "Constant rule"] or ["Constant rule"]
    return " ".join(RULE_WHY[r] for r in main[:2])


def differentiate(state: Any, x: Any, style: DiffStyle = DiffStyle()) -> list[Step]:
    """Steps that evaluate every ``d/dx`` in ``state``, outermost operation first."""
    steps: list[Step] = []
    for _ in range(MAX_LAYERS):
        if not state.has(sp.Derivative):
            break
        rules: list[str] = []

        def one(node: Any, rules: list[str] = rules) -> Any:
            if node.variables != (x,):
                raise Unsupported("derivative in another variable")
            rule, out = apply_rule(node.expr, x, style)
            rules.append(rule)
            return out

        state = state.replace(lambda n: isinstance(n, sp.Derivative), one)
        steps.append(Step(_rules_name(rules), _rules_why(rules), state))
    else:
        raise Unsupported("too many layers")
    back = unexp(state)
    if back != state:
        steps.append(Step("Rewrite back", r"$e^{g \ln f} = f^g$.", back))
        state = back
    tidy = simplest(state)
    if tidy != state:
        steps.append(Step("Simplify", "Collect and tidy the result.", tidy))
    return steps


def unexp(e: Any) -> Any:
    """e^{g·ln f} -> f^g (undoes "Rewrite as exponential")."""

    def is_exp_log(n: Any) -> bool:
        return (
            isinstance(n, sp.exp)
            and n.args[0].is_Mul
            and sum(isinstance(a, sp.log) for a in n.args[0].args) == 1
        )

    def back(n: Any) -> Any:
        (log_f,) = [a for a in n.args[0].args if isinstance(a, sp.log)]
        return sp.Pow(log_f.args[0], n.args[0] / log_f)

    return e.replace(is_exp_log, back)


def simplest(e: Any) -> Any:
    """A clearly shorter standard form of ``e``, or ``e`` itself.

    A rewrite must save at least ``MIN_SAVING`` operations: factoring x² cos x + 2x sin x
    into x(x cos x + 2 sin x) saves one and reads worse, so it is not taken.
    """
    candidates = []
    for f in (sp.cancel, sp.factor, sp.simplify):
        try:
            candidates.append(_tidy_sign(f(e)))
        except (sp.PolynomialError, TypeError, ValueError):
            continue
    if e.is_polynomial() and not e.is_Mul:
        candidates = [c for c in candidates if not c.is_Mul]  # keep polynomials expanded
    best = min(candidates, key=sp.count_ops, default=e)
    if sp.count_ops(best) <= sp.count_ops(e) - MIN_SAVING:
        return best
    return _tidy_sign(e)


MIN_SAVING = 2


def _tidy_sign(e: Any) -> Any:
    """-(a - b)·c/2 -> (b - a)·c/2: push a negative coefficient into a sum factor."""
    if not e.is_Mul:
        return e
    coeff, rest = e.as_coeff_Mul()
    if not (coeff.is_number and coeff < 0):
        return e
    factors = list(sp.Mul.make_args(rest))
    for i, f in enumerate(factors):
        if f.is_Add:
            factors[i] = sp.expand(-f)
            return sp.Mul(-coeff, *factors)
    return e


# -- integrals -------------------------------------------------------------------------

INTEGRAL_WHY = {
    "Constant rule": r"$\int c\,dx = cx$.",
    "Power rule": r"$\int x^n\,dx = \frac{x^{n+1}}{n+1}$ for $n \ne -1$.",
    "Log rule": r"$\int \frac{1}{x}\,dx = \ln|x|$.",
    "Exponential rule": r"$\int e^x\,dx = e^x$ and $\int a^x\,dx = \frac{a^x}{\ln a}$.",
    "Trig integral": r"Standard integrals such as $\int \cos x\,dx = \sin x$.",
    "Inverse trig integral": r"$\int \frac{dx}{a^2+x^2} = \frac{1}{a}\arctan\frac{x}{a}$ and "
    r"$\int \frac{dx}{\sqrt{a^2-x^2}} = \arcsin\frac{x}{a}$.",
    "Hyperbolic integral": r"$\int \cosh x\,dx = \sinh x$ and $\int \sinh x\,dx = \cosh x$.",
    "Standard integral": "A standard antiderivative (checked by differentiating it).",
}


def linear_inner(g: Any, x: Any) -> tuple[Any, Any] | None:
    """(a, b) when g = a·x + b with a constant a ≠ 0."""
    if not g.has(x):
        return None
    try:
        poly = sp.Poly(g, x)
    except sp.PolynomialError:
        return None
    if poly.degree() != 1:
        return None
    a, b = poly.all_coeffs()
    if a.has(x) or b.has(x):
        return None
    return a, b


def table_integral(core: Any, x: Any) -> tuple[str, Any] | None:
    """Antiderivative of one table form, allowing a linear inside ``a·x + b``."""
    if not core.has(x):
        return "Constant rule", core * x
    if core == x:
        return "Power rule", x**2 / 2
    if core.is_Pow:
        base, exp = core.as_base_exp()
        lin = linear_inner(base, x)
        if lin is not None and not exp.has(x):
            a, _ = lin
            if exp == -1:
                return "Log rule", sp.log(sp.Abs(base)) / a
            return "Power rule", base ** (exp + 1) / (a * (exp + 1))
        lin = linear_inner(exp, x)
        if lin is not None and not base.has(x):
            a, _ = lin
            return "Exponential rule", core / (a * sp.log(base))
        if exp in (-1, sp.Rational(-1, 2)) and base.free_symbols <= {x}:
            return _inverse_trig(base, exp, x)
        if exp == 2 and isinstance(base, (sp.sec, sp.csc)):
            lin = linear_inner(base.args[0], x)
            if lin is not None:
                a, _ = lin
                g = base.args[0]
                f = sp.tan(g) if isinstance(base, sp.sec) else -sp.cot(g)
                return "Trig integral", f / a
        return None
    if core.is_Mul and len(core.args) == 2:
        p, q = core.args
        for s, t, f in ((sp.sec, sp.tan, sp.sec), (sp.csc, sp.cot, lambda g: -sp.csc(g))):
            if {type(p), type(q)} == {s, t} and p.args == q.args:
                lin = linear_inner(p.args[0], x)
                if lin is not None:
                    return "Trig integral", f(p.args[0]) / lin[0]
        return None
    if len(core.args) == 1:
        g = core.args[0]
        lin = linear_inner(g, x)
        if lin is None:
            return None
        a = lin[0]
        simple: dict[type, tuple[str, Callable[[Any], Any]]] = {
            sp.exp: ("Exponential rule", sp.exp),
            sp.sin: ("Trig integral", lambda g: -sp.cos(g)),
            sp.cos: ("Trig integral", sp.sin),
            sp.tan: ("Trig integral", lambda g: -sp.log(sp.Abs(sp.cos(g)))),
            sp.cot: ("Trig integral", lambda g: sp.log(sp.Abs(sp.sin(g)))),
            sp.sinh: ("Hyperbolic integral", sp.cosh),
            sp.cosh: ("Hyperbolic integral", sp.sinh),
        }
        entry = simple.get(type(core))
        if entry is not None:
            return entry[0], entry[1](g) / a
    return None


def _inverse_trig(base: Any, exp: Any, x: Any) -> tuple[str, Any] | None:
    """1/(k + x^2) and 1/sqrt(k - x^2) with a positive constant k."""
    try:
        poly = sp.Poly(base, x)
    except sp.PolynomialError:
        return None
    if poly.degree() != 2:
        return None
    c2, c1, c0 = poly.all_coeffs()
    if c1 != 0 or not (c0.is_positive and c2 in (1, -1)):
        return None
    a = sp.sqrt(c0)
    if exp == -1 and c2 == 1:
        return "Inverse trig integral", sp.atan(x / a) / a
    if exp == sp.Rational(-1, 2) and c2 == -1:
        return "Inverse trig integral", sp.asin(x / a)
    return None


def split_terms(integrand: Any, x: Any) -> list[tuple[Any, Any]]:
    """integrand = Σ c·core with each c free of x."""
    out = []
    for term in sp.Add.make_args(integrand):
        c, core = term.as_independent(x, as_Add=False)
        out.append((c, core))
    return out


def antiderivative(
    integrand: Any, x: Any, allow_standard: bool = False, allow_expand: bool = True
) -> tuple[list[Step], Any]:
    """Steps from ``∫ integrand dx`` to an antiderivative, using linearity and the table.

    Raises ``Unsupported`` when a term isn't in the table. With ``allow_standard`` a term
    outside the table may instead be integrated by SymPy as one "standard integral" step
    (it is still verified by differentiation, like every step).
    """
    steps: list[Step] = []
    terms = split_terms(integrand, x)
    found = [table_integral(core, x) for _, core in terms]
    if any(f is None for f in found) and allow_expand:
        expanded = sp.expand(integrand)
        if expanded != integrand:
            terms2 = split_terms(expanded, x)
            found2 = [table_integral(core, x) for _, core in terms2]
            if all(f is not None for f in found2) or (allow_standard and len(terms2) > 1):
                steps.append(
                    Step(
                        "Expand",
                        "Multiply out so every term is a standard form.",
                        sp.Integral(expanded, x),
                    )
                )
                terms, found = terms2, found2
    resolved: list[tuple[str, Any]] = []
    for (_c, core), f in zip(terms, found, strict=True):
        if f is None:
            if not allow_standard:
                raise Unsupported(f"no table entry for {core}")
            got = sp.integrate(core, x)
            if got.has(sp.Integral) or sp.count_ops(got) > 40:
                raise Unsupported(f"no simple antiderivative for {core}")
            f = ("Standard integral", got)
        resolved.append(f)
    if len(terms) > 1 or terms[0][0] != 1:
        split = sp.Add(*[c * sp.Integral(core, x) for c, core in terms])
        name = "Sum rule" if len(terms) > 1 else "Constant multiple rule"
        why = (
            "Integrate term by term, with constants in front."
            if len(terms) > 1
            else "Constant factors come out of the integral."
        )
        steps.append(Step(name, why, split))
    rules = [r for r, _ in resolved]
    result = sp.Add(*[c * f for (c, _), (_, f) in zip(terms, resolved, strict=True)])
    main = list(dict.fromkeys(rules))
    steps.append(
        Step(
            " + ".join(main[:3]),
            " ".join(INTEGRAL_WHY[r] for r in main[:2]),
            result,
        )
    )
    tidy = simplest(result)
    if tidy != result:
        steps.append(Step("Simplify", "Tidy the antiderivative.", tidy))
    return steps, steps[-1].state

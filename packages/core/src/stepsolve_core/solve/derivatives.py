"""Derivative methods: standard rules, product rule instead of quotient rule, simplify
first, logarithmic differentiation, and the limit definition."""

from __future__ import annotations

from typing import Any

import sympy as sp

from stepsolve_core.solve.calculus import D, DiffStyle, Unsupported, differentiate, simplest
from stepsolve_core.solve.model import Frac, Method, Problem, Step
from stepsolve_core.solve.render import latex

H = sp.Symbol("h", real=True)


def _parts(p: Problem) -> tuple[Any, Any, int]:
    d = p.obj
    ((var, order),) = d.variable_count
    return d.expr, var, int(order)


def _chain(f: Any, x: Any, order: int, style: DiffStyle) -> tuple[list[Step], Any]:
    """Steps for the ``order``-th derivative, one derivative at a time.

    While working on derivative k, each state is wrapped in the derivatives still to
    come, so it always equals the final answer (and the verifier can check it).
    """
    steps: list[Step] = []
    current = f
    for k in range(order):
        remaining = order - 1 - k
        inner = differentiate(D(current, x), x, style)
        for s in inner:
            state = sp.Derivative(s.state, (x, remaining)) if remaining else s.state
            rule = s.rule if order == 1 else f"{s.rule} (derivative {k + 1})"
            steps.append(Step(rule, s.why, state))
        current = inner[-1].state if inner else sp.diff(current, x)
    return steps, current


def _top_rule(f: Any, x: Any, style: DiffStyle) -> str:
    from stepsolve_core.solve.calculus import apply_rule  # noqa: PLC0415

    return apply_rule(f, x, style)[0]


def standard_rules(p: Problem) -> Method | None:
    f, x, order = _parts(p)
    style = DiffStyle(quotient=True)
    steps, answer = _chain(f, x, order, style)
    top = _top_rule(f, x, style)
    names = {
        "Quotient rule": (
            "quotient_rule",
            "Quotient rule",
            "The function is one expression divided by another.",
        ),
        "Product rule": (
            "product_rule",
            "Product rule",
            "The function is a product of two parts that both depend on x.",
        ),
        "Chain rule": ("chain_rule", "Chain rule", "The function is one function inside another."),
    }
    mid, name, when = names.get(
        top,
        ("basic_rules", "Basic rules", "A sum of powers and standard functions: go term by term."),
    )
    return Method(mid, name, when, p.obj, steps, answer)


def product_instead(p: Problem) -> Method | None:
    """d/dx (f/g) as d/dx (f · g^{-1}): product rule plus chain rule, no quotient rule."""
    f, x, order = _parts(p)
    num, den = sp.fraction(f)
    if not (num.has(x) and den.has(x)) or order != 1:
        return None
    steps = [
        Step(
            "Rewrite as a product",
            r"Dividing is multiplying by a negative power: $\frac{f}{g} = f \cdot g^{-1}$.",
            relation="note",
            note=rf"{latex(f)} = \left({latex(num)}\right)\left({latex(den)}\right)^{{-1}}",
        )
    ]
    style = DiffStyle(quotient=False)
    first_rule, first = _product_layer(num, den, x)
    steps.append(Step(first_rule, r"$(fg)' = f'g + fg'$.", first))
    rest = differentiate(first, x, style)
    steps.extend(rest)
    answer = steps[-1].state
    return Method(
        "product_with_negative_power",
        "Product rule with a negative power",
        "Instead of the quotient rule, if you'd rather remember one rule fewer.",
        p.obj,
        steps,
        answer,
    )


def _product_layer(num: Any, den: Any, x: Any) -> tuple[str, Any]:
    inv = sp.Pow(den, -1, evaluate=False)
    return "Product rule", D(num, x) * inv + num * D(sp.Pow(den, -1), x)


def simplify_first(p: Problem) -> Method | None:
    f, x, order = _parts(p)
    g = simplest(f)
    if g == f or sp.count_ops(g) >= sp.count_ops(f) - 1:
        expanded = sp.expand(f)
        if expanded == f or sp.count_ops(expanded) >= sp.count_ops(f):
            return None
        g = expanded
    steps = [
        Step(
            "Simplify first",
            "A simpler function has an easier derivative; this one cancels or expands neatly.",
            sp.Derivative(g, (x, order)),
        )
    ]
    more, answer = _chain(g, x, order, DiffStyle())
    steps.extend(more)
    return Method(
        "simplify_first",
        "Simplify, then differentiate",
        "The function simplifies before you differentiate it.",
        p.obj,
        steps,
        answer,
    )


def log_differentiation(p: Problem) -> Method | None:
    f, x, order = _parts(p)
    if order != 1:
        return None
    logged = _log_abs_expanded(f, x)
    if logged is None:
        return None
    variable_exponent, terms = logged
    if not variable_exponent and len(terms) < 3:
        return None
    expanded = sp.Add(*terms)
    lhs = r"\ln y" if variable_exponent else r"\ln |y|"
    note = rf"y = {latex(f)} \;\Rightarrow\; {lhs} = {latex(expanded)}"
    steps = [
        Step(
            "Take logs of both sides",
            r"Logs turn products, quotients and powers into sums: $\ln|ab| = \ln|a| + \ln|b|$, "
            r"$\ln|a^n| = n \ln|a|$.",
            relation="note",
            note=note,
            claims=((sp.log(sp.Abs(f)), expanded),),
        ),
        Step(
            "Differentiate both sides",
            r"By the chain rule $\frac{d}{dx}\ln|y| = \frac{y'}{y}$, so $y' = y \cdot "
            r"\frac{d}{dx}\ln|y|$.",
            f * D(expanded, x),
        ),
    ]
    steps.extend(differentiate(f * D(expanded, x), x, DiffStyle()))
    return Method(
        "log_differentiation",
        "Logarithmic differentiation",
        "Variable in an exponent, or a product/quotient of many factors.",
        p.obj,
        steps,
        steps[-1].state,
    )


def _log_abs_expanded(f: Any, x: Any) -> tuple[bool, list[Any]] | None:
    """ln|f| as a sum: n·ln|g| per factor g^n, or n·ln g when n depends on x (g > 0)."""
    num, den = sp.fraction(sp.together(f))
    terms: list[Any] = []
    variable_exponent = False
    for part, sign in ((num, 1), (den, -1)):
        for factor in sp.Mul.make_args(part):
            if not factor.has(x):
                if factor not in (1, -1):
                    terms.append(sign * sp.log(sp.Abs(factor)))
                continue
            base, exp = factor.as_base_exp()
            if exp.has(x):
                if not base.has(x):
                    terms.append(sign * exp * sp.log(base))
                    continue
                variable_exponent = True
                terms.append(sign * exp * sp.log(base))
            else:
                terms.append(sign * exp * sp.log(sp.Abs(base)))
    if len(terms) < 2 and not variable_exponent:
        return None
    return variable_exponent, terms


def limit_definition(p: Problem) -> Method | None:
    f, x, order = _parts(p)
    if order != 1 or sp.count_ops(f) > 12:
        return None
    ok_poly = f.is_polynomial(x) and sp.degree(f, x) <= 3
    ok_simple = f in (1 / x, sp.sqrt(x)) or (
        f.is_Pow and f.exp == -1 and f.base.is_polynomial(x) and sp.degree(f.base, x) == 1
    )
    if not (ok_poly or ok_simple):
        return None
    shifted = f.subs(x, x + H)
    quotient = (shifted - f) / H
    start = sp.Limit(Frac(shifted - f, H), H, 0, dir="+-")
    steps = [
        Step(
            "Definition of the derivative",
            r"$f'(x) = \lim_{h \to 0} \frac{f(x+h) - f(x)}{h}$.",
            start,
        )
    ]
    if ok_poly:
        top = sp.expand(shifted - f)
        steps.append(
            Step(
                "Expand the top",
                "Multiply out f(x + h); the terms without h cancel against f(x).",
                sp.Limit(Frac(top, H), H, 0, dir="+-"),
                relation="inner",
            )
        )
        cancelled = sp.expand(top / H)
    elif f == sp.sqrt(x):
        conj = sp.sqrt(x + H) + sp.sqrt(x)
        steps.append(
            Step(
                "Multiply by the conjugate",
                r"$(\sqrt{a} - \sqrt{b})(\sqrt{a} + \sqrt{b}) = a - b$ clears the roots on top.",
                sp.Limit(
                    Frac(H, sp.Mul(H, conj, evaluate=False)),
                    H,
                    0,
                    dir="+-",
                ),
                relation="inner",
            )
        )
        cancelled = 1 / conj
    else:
        together = sp.together(quotient)
        steps.append(
            Step(
                "Combine the fractions",
                "Put f(x + h) − f(x) over a common denominator.",
                sp.Limit(together, H, 0, dir="+-"),
                relation="inner",
            )
        )
        cancelled = sp.cancel(together)
    steps.append(
        Step(
            "Cancel h",
            "Every term on top has a factor of h, which cancels the h below.",
            sp.Limit(cancelled, H, 0, dir="+-"),
            relation="inner",
        )
    )
    answer = simplest(cancelled.subs(H, 0))
    steps.append(Step("Let h → 0", "Nothing is undefined any more, so substitute h = 0.", answer))
    return Method(
        "limit_definition",
        "From the definition",
        "To see where the rules come from (simple functions only).",
        p.obj,
        steps,
        answer,
    )


METHODS = [standard_rules, product_instead, simplify_first, log_differentiation, limit_definition]

__all__ = ["METHODS", "Unsupported"]

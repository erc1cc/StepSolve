"""Equation methods (one unknown, real solutions): isolate the variable, factor,
quadratic formula, complete the square, clear denominators, square both sides.

Steps that can add solutions (squaring, multiplying by an expression) use the
``implies`` relation, and every such method ends with a ``filter`` step that checks the
candidates in the original equation, the way a student is taught to.
"""

from __future__ import annotations

from typing import Any

import sympy as sp

from stepsolve_core.solve.calculus import Unsupported, simplest
from stepsolve_core.solve.model import Disj, Frac, Method, Problem, SolSet, Step, Text
from stepsolve_core.solve.render import latex


def eq(lhs: Any, rhs: Any) -> Any:
    return sp.Eq(lhs, rhs, evaluate=False)


def _sides(p: Problem) -> tuple[Any, Any, Any]:
    return p.obj.lhs, p.obj.rhs, p.var


def _sorted(values: list[Any]) -> tuple[Any, ...]:
    def key(v: Any) -> Any:
        try:
            return (0, float(sp.re(sp.N(v))))
        except TypeError:
            return (1, 0.0)

    return tuple(sorted(values, key=key))


def _real_values(values: list[Any]) -> list[Any]:
    out: list[Any] = []
    for v in values:
        v = simplest(v)
        if v.is_real is False:
            continue
        if not any(sp.simplify(v - w) == 0 for w in out):
            out.append(v)
    return out


def _finish(var: Any, eqs: list[Any], steps: list[Step], filtered_from: Any = None) -> Any:
    """Last steps: list the solutions, and check them if a step could add extras."""
    values = _real_values([e.rhs for e in eqs])
    final = SolSet(var, _sorted(values))
    if filtered_from is None:
        steps.append(Step("Solution", "Read off the solutions.", final))
        return final
    steps.append(
        Step(
            "Candidates",
            "These solve the transformed equation; some may not solve the original.",
            final,
        )
    )
    keep = [v for v in values if _checks(filtered_from, var, v)]
    dropped = [v for v in values if v not in keep]
    kept = SolSet(var, _sorted(keep))
    why = "Plug each candidate into the original equation."
    if dropped:
        why += " " + ", ".join(f"${latex(var)} = {latex(v)}$" for v in dropped) + " does not work."
    steps.append(Step("Check the candidates", why, kept, relation="filter"))
    return kept


def _checks(original: Any, var: Any, v: Any) -> bool:
    lhs, rhs = original.lhs.subs(var, v), original.rhs.subs(var, v)
    if lhs.has(sp.zoo, sp.nan) or rhs.has(sp.zoo, sp.nan):
        return False
    try:
        if not (lhs.is_real is not False and rhs.is_real is not False):
            return False
        return bool(sp.simplify(lhs - rhs) == 0)
    except TypeError:
        return False


# -- isolate -------------------------------------------------------------------------


def _occurrences(e: Any, var: Any) -> int:
    return sum(1 for n in sp.preorder_traversal(e) if n == var)


def isolate(p: Problem) -> Method | None:
    lhs, rhs, x = _sides(p)
    steps: list[Step] = []
    poly = _poly(lhs - rhs, x)
    if poly is not None and poly.degree() == 1 and _occurrences(lhs, x) + _occurrences(rhs, x) > 1:
        a, b = poly.all_coeffs()
        steps.append(
            Step(
                "Collect like terms",
                "Get the x-terms on one side and the numbers on the other.",
                eq(sp.Mul(a, x, evaluate=False) if a != 1 else x, -b),
            )
        )
        lhs, rhs = (a * x, -b)
    elif _occurrences(lhs, x) + _occurrences(rhs, x) != 1:
        return None
    if not lhs.has(x):
        lhs, rhs = rhs, lhs
        steps.append(Step("Swap sides", "Put the side with x on the left.", eq(lhs, rhs)))
    branches = [rhs]
    implied = False
    for _ in range(12):
        if lhs == x:
            break
        out = _undo(lhs, branches, x)
        if out is None:
            return None
        rule, why, lhs, branches, imp = out
        implied = implied or imp
        if not branches:
            final = SolSet(x, ())
            steps.append(Step(rule, why, final))
            return Method("isolate", "Isolate the variable", ISOLATE_WHEN, p.obj, steps, final)
        state = (
            eq(lhs, branches[0])
            if len(branches) == 1
            else Disj(tuple(eq(lhs, b) for b in branches))
        )
        steps.append(Step(rule, why, state, relation="implies" if imp else "equal"))
    else:
        return None
    final = _finish(x, [eq(x, b) for b in branches], steps, p.obj if implied else None)
    return Method("isolate", "Isolate the variable", ISOLATE_WHEN, p.obj, steps, final)


ISOLATE_WHEN = "The unknown appears once (or only in x-terms): undo each operation in turn."


def _undo(lhs: Any, rhs: list[Any], x: Any) -> tuple[str, str, Any, list[Any], bool] | None:
    """Undo the outermost operation on the side with x, applied to every branch."""
    if lhs.is_Add:
        inner, rest = lhs.as_independent(x, as_Add=True)[::-1]
        if rest == 0:
            return None
        verb = "Subtract" if rest.could_extract_minus_sign() is False else "Add"
        shown = rest if verb == "Subtract" else -rest
        return (
            f"{verb} ${latex(shown)}$",
            "Do the same to both sides to keep them equal.",
            inner,
            [simplest(r - rest) for r in rhs],
            False,
        )
    if lhs.is_Mul:
        c, inner = lhs.as_independent(x, as_Add=False)
        if c == 1:
            return None
        return (
            f"Divide by ${latex(c)}$",
            "Divide both sides by the number in front.",
            inner,
            [simplest(r / c) for r in rhs],
            False,
        )
    if lhs.is_Pow:
        base, n = lhs.as_base_exp()
        if base.has(x) and n.is_number:
            if n == -1:
                return (
                    "Take reciprocals",
                    r"If $\frac{1}{a} = b$ then $a = \frac{1}{b}$.",
                    base,
                    [simplest(1 / r) for r in rhs if r != 0],
                    False,
                )
            if n.is_Integer and n > 0 and n % 2 == 0:
                roots: list[Any] = []
                for r in rhs:
                    if r.is_negative:
                        continue
                    root = simplest(r ** sp.Rational(1, int(n)))
                    roots.extend([root, -root] if root != 0 else [root])
                if not roots:
                    return (
                        "No real solutions",
                        "An even power is never negative.",
                        base,
                        [],
                        False,
                    )
                return (
                    r"Take $\pm$ roots",
                    rf"An even power: both ${latex(base)} = \pm\sqrt[{n}]{{\cdot}}$ work."
                    if n != 2
                    else r"Square roots: if $a^2 = b$ then $a = \pm\sqrt{b}$.",
                    base,
                    roots,
                    False,
                )
            if n.is_Integer and n > 0:
                return (
                    "Take the cube root" if n == 3 else f"Take the root of order {n}",
                    "An odd root keeps the sign, so there is exactly one real answer.",
                    base,
                    [simplest(sp.real_root(r, int(n))) for r in rhs],
                    False,
                )
            if n == sp.Rational(1, 2):
                return (
                    "Square both sides",
                    "Squaring can add solutions, so check them at the end.",
                    base,
                    [sp.expand(r**2) for r in rhs],
                    True,
                )
            return None
        if not base.has(x):
            return (
                "Take logs",
                r"$a^g = b \Rightarrow g = \frac{\ln b}{\ln a}$.",
                n,
                [simplest(sp.log(r) / sp.log(base)) for r in rhs if r.is_positive is not False],
                False,
            )
        return None
    if isinstance(lhs, sp.exp):
        return (
            "Take ln of both sides",
            r"$\ln e^g = g$.",
            lhs.args[0],
            [simplest(sp.log(r)) for r in rhs if r.is_positive is not False],
            False,
        )
    if isinstance(lhs, sp.log):
        return (
            "Exponentiate both sides",
            r"$e^{\ln g} = g$.",
            lhs.args[0],
            [simplest(sp.exp(r)) for r in rhs],
            False,
        )
    if isinstance(lhs, sp.Abs):
        return (
            r"Split $|a| = b$",
            r"$|a| = b$ means $a = b$ or $a = -b$ (when $b \ge 0$).",
            lhs.args[0],
            [s for r in rhs if r.is_negative is not True for s in ([r, -r] if r != 0 else [r])],
            False,
        )
    return None


# -- polynomials ---------------------------------------------------------------------


def _poly(e: Any, x: Any) -> Any:
    try:
        e = sp.expand(e)
        if not e.is_polynomial(x):
            return None
        poly = sp.Poly(e, x)
    except sp.PolynomialError:
        return None
    if any(c.has(x) for c in poly.all_coeffs()):
        return None
    return poly


def _standard_form(p: Problem, steps: list[Step]) -> Any:
    lhs, rhs, x = _sides(p)
    poly = _poly(lhs - rhs, x)
    if poly is None:
        return None
    expr = poly.as_expr()
    if rhs != 0 or sp.expand(lhs) != lhs:
        steps.append(
            Step(
                "Standard form",
                "Move everything to one side, so the other side is 0.",
                eq(expr, 0),
            )
        )
    return poly


def factoring(p: Problem) -> Method | None:
    x = p.var
    steps: list[Step] = []
    poly = _standard_form(p, steps)
    if poly is None or poly.degree() < 2:
        return None
    expr = poly.as_expr()
    _, factors = sp.factor_list(expr, x)
    nonconst = [(f, k) for f, k in factors if f.has(x)]
    if len(nonconst) == 1 and nonconst[0][1] == 1:
        return None  # doesn't factor over the rationals
    factored = sp.factor(expr)
    steps.append(Step("Factor", "Write the polynomial as a product.", eq(factored, 0)))
    zero = Disj(tuple(eq(f, 0) for f, _ in nonconst))
    steps.append(
        Step("Zero product property", "A product is 0 exactly when one of its factors is 0.", zero)
    )
    roots: list[Any] = []
    for f, _ in nonconst:
        roots.extend(sp.solveset(f, x, sp.S.Reals))
    if len(nonconst) > 1 or any(sp.degree(f, x) > 1 for f, _ in nonconst):
        steps.append(
            Step(
                "Solve each factor",
                "Each factor is a simple equation.",
                Disj(tuple(eq(x, r) for r in _sorted(_real_values(roots))))
                if roots
                else Text(r"\text{no real solutions}", SolSet(x, ())),
            )
        )
    final = _finish(x, [eq(x, r) for r in roots], steps)
    return Method(
        "factoring",
        "Factoring",
        "The polynomial factors into simple pieces.",
        p.obj,
        steps,
        final,
    )


def quadratic_formula(p: Problem) -> Method | None:
    x = p.var
    steps: list[Step] = []
    poly = _standard_form(p, steps)
    if poly is None or poly.degree() != 2:
        return None
    a, b, c = poly.all_coeffs()
    disc = b**2 - 4 * a * c
    steps.append(
        Step(
            "Read off a, b, c",
            r"For $ax^2 + bx + c = 0$.",
            relation="note",
            note=rf"a = {latex(a)},\quad b = {latex(b)},\quad c = {latex(c)}",
        )
    )
    steps.append(
        Step(
            "Discriminant",
            r"$\Delta = b^2 - 4ac$ tells you how many real solutions there are.",
            relation="note",
            note=rf"\Delta = ({latex(b)})^2 - 4({latex(a)})({latex(c)}) = {latex(disc)}",
            claims=((disc, sp.expand(b**2 - 4 * a * c)),),
        )
    )
    if disc.is_negative:
        final = SolSet(x, ())
        steps.append(
            Step(
                "No real solutions",
                r"$\Delta < 0$: the square root of a negative number is not real.",
                final,
            )
        )
    else:
        roots = [(-b + sp.sqrt(disc)) / (2 * a), (-b - sp.sqrt(disc)) / (2 * a)]
        plugged = Disj(
            tuple(
                eq(x, Frac(-b + s * sp.sqrt(disc, evaluate=False), 2 * a))
                for s in ((1, -1) if disc != 0 else (1,))
            )
        )
        steps.append(
            Step(
                "Quadratic formula",
                r"$x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$.",
                plugged,
            )
        )
        final = _finish(x, [eq(x, r) for r in roots], steps)
    return Method(
        "quadratic_formula",
        "Quadratic formula",
        "Any quadratic; always works, even when it doesn't factor.",
        p.obj,
        steps,
        final,
    )


def completing_square(p: Problem) -> Method | None:
    x = p.var
    steps: list[Step] = []
    poly = _standard_form(p, steps)
    if poly is None or poly.degree() != 2:
        return None
    a, b, c = poly.all_coeffs()
    bb, cc = b / a, c / a
    if a != 1:
        steps.append(
            Step(f"Divide by ${latex(a)}$", "Make the x² coefficient 1.", eq(x**2 + bb * x + cc, 0))
        )
    if bb == 0:
        return None
    steps.append(
        Step("Move the constant", "Keep only the x-terms on the left.", eq(x**2 + bb * x, -cc))
    )
    half = bb / 2
    k = simplest(-cc + half**2)
    steps.append(
        Step(
            "Add the square of half the x-coefficient",
            rf"Half of ${latex(bb)}$ is ${latex(half)}$; add ${latex(half**2)}$ to both sides.",
            eq(sp.Add(x**2, bb * x, half**2, evaluate=False), sp.Add(-cc, half**2, evaluate=False)),
        )
    )
    square = sp.Pow(x + half, 2, evaluate=False)
    steps.append(Step("Write as a square", r"$x^2 + 2hx + h^2 = (x + h)^2$.", eq(square, k)))
    if k.is_negative:
        final = SolSet(x, ())
        steps.append(Step("No real solutions", "A square can't be negative.", final))
    else:
        r = simplest(sp.sqrt(k))
        branches = (eq(x + half, r), eq(x + half, -r)) if r != 0 else (eq(x + half, 0),)
        steps.append(
            Step(
                r"Take $\pm$ square roots",
                r"$a^2 = b \Rightarrow a = \pm\sqrt{b}$.",
                Disj(branches),
            )
        )
        roots = [simplest(-half + r), simplest(-half - r)]
        final = _finish(x, [eq(x, v) for v in roots], steps)
    return Method(
        "completing_square",
        "Completing the square",
        "A quadratic, especially when you also want its vertex form.",
        p.obj,
        steps,
        final,
    )


def _polynomial_finish(poly: Any, x: Any, steps: list[Step]) -> list[Any]:
    expr = poly.as_expr()
    if poly.degree() == 1:
        a, b = poly.all_coeffs()
        steps.append(Step("Solve", "A linear equation.", eq(x, -b / a)))
        return [-b / a]
    factored = sp.factor(expr)
    if factored != expr:
        steps.append(Step("Factor", "Write the polynomial as a product.", eq(factored, 0)))
    roots = list(sp.solveset(expr, x, sp.S.Reals))
    steps.append(
        Step(
            "Zero product property" if factored != expr else "Solve",
            "A product is 0 exactly when one of its factors is 0.",
            Disj(tuple(eq(x, r) for r in roots))
            if roots
            else Text(r"\text{no real solutions}", SolSet(x, ())),
        )
    )
    return roots


def clear_denominators(p: Problem) -> Method | None:
    lhs, rhs, x = _sides(p)
    dens = [sp.fraction(sp.together(t))[1] for side in (lhs, rhs) for t in sp.Add.make_args(side)]
    dens = [d for d in dens if d.has(x)]
    if not dens:
        return None
    lcd = sp.lcm_list(dens) if len(dens) > 1 else dens[0]
    new_l, new_r = sp.expand(sp.cancel(lhs * lcd)), sp.expand(sp.cancel(rhs * lcd))
    poly = _poly(new_l - new_r, x)
    if poly is None or poly.degree() < 1:
        return None
    steps = [
        Step(
            rf"Multiply by ${latex(sp.factor(lcd))}$",
            "Multiply both sides by the common denominator to clear the fractions. "
            "This can add solutions that make a denominator 0, so check at the end.",
            eq(new_l, new_r),
            relation="implies",
        )
    ]
    if new_r != 0:
        steps.append(Step("Standard form", "Move everything to one side.", eq(poly.as_expr(), 0)))
    roots = _polynomial_finish(poly, x, steps)
    final = _finish(x, [eq(x, r) for r in roots], steps, p.obj)
    return Method(
        "clear_denominators",
        "Clear the denominators",
        "x appears in a denominator.",
        p.obj,
        steps,
        final,
    )


def square_both_sides(p: Problem) -> Method | None:
    lhs, rhs, x = _sides(p)
    expr = lhs - rhs
    roots = [
        t
        for t in sp.Add.make_args(sp.expand(expr))
        if any(
            n.is_Pow and n.exp == sp.Rational(1, 2) and n.base.has(x)
            for n in sp.preorder_traversal(t)
        )
    ]
    if len(roots) != 1 or _occurrences(expr, x) < 2:
        return None
    (root_term,) = roots
    other = sp.expand(root_term - expr)  # root_term = other
    steps: list[Step] = []
    if (lhs, rhs) != (root_term, other):
        steps.append(
            Step("Isolate the root", "Get the square root alone on one side.", eq(root_term, other))
        )
    squared_l, squared_r = sp.expand(root_term**2), sp.expand(other**2)
    steps.append(
        Step(
            "Square both sides",
            "Squaring can add solutions, so check them at the end.",
            eq(squared_l, squared_r),
            relation="implies",
        )
    )
    poly = _poly(squared_l - squared_r, x)
    if poly is None or poly.degree() < 1:
        return None
    steps.append(Step("Standard form", "Move everything to one side.", eq(poly.as_expr(), 0)))
    found = _polynomial_finish(poly, x, steps)
    final = _finish(x, [eq(x, r) for r in found], steps, p.obj)
    return Method(
        "square_both_sides",
        "Square both sides",
        "A square root of an expression with x, plus other x-terms.",
        p.obj,
        steps,
        final,
    )


METHODS = [
    isolate,
    factoring,
    quadratic_formula,
    completing_square,
    clear_denominators,
    square_both_sides,
]

__all__ = ["METHODS", "Unsupported"]

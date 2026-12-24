"""Integral methods: basic rules, u-substitution, integration by parts, partial
fractions, trig identities and trig substitution.

Each builder works on the indefinite integral and returns a ``Chain``. For a definite
integral the same chain is converted: integrals get bounds (new bounds after a
substitution), finished pieces become ``[F]_a^b``, and the steps that substitute back
are dropped, because the bounds were changed instead.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import sympy as sp

from stepsolve_core.solve.calculus import (
    D,
    Unsupported,
    antiderivative,
    linear_inner,
    simplest,
    table_integral,
)
from stepsolve_core.solve.model import Evaluated, Method, Problem, Step
from stepsolve_core.solve.render import latex

SUB_NAMES = ("u", "w", "s", "z")
THETA = sp.Symbol("theta", real=True)


@dataclass
class Chain:
    steps: list[Step]
    answer: Any
    subs: dict[Any, Any] = field(default_factory=dict)  # {u: g(x)}
    cut: int | None = None  # steps from here on substitute back (indefinite only)


Builder = Callable[[Any, Any], Chain | None]


def _fresh(p_symbols: tuple[Any, ...], names: tuple[str, ...] = SUB_NAMES) -> Any:
    taken = {s.name for s in p_symbols}
    for n in names:
        if n not in taken:
            return sp.Symbol(n, real=True)
    raise Unsupported("no free letter for a substitution")


def _scaled(c: Any, steps: list[Step]) -> list[Step]:
    if c == 1:
        return steps
    return [Step(s.rule, s.why, c * s.state, s.relation, s.note, s.claims) for s in steps]


# -- basic rules ---------------------------------------------------------------------


def basic(f: Any, x: Any, symbols: tuple[Any, ...]) -> Chain | None:
    steps, answer = antiderivative(f, x)
    return Chain(steps, answer)


# -- u-substitution ------------------------------------------------------------------


def _u_candidates(f: Any, x: Any) -> list[Any]:
    found: list[Any] = []
    for n in sp.preorder_traversal(f):
        if n == x or not n.has(x) or n.is_Number:
            continue
        if n.is_Pow:
            if n.base != x and n.base.has(x):
                found.append(n.base)
            if n.exp.has(x):
                found.append(n.exp)
        elif isinstance(n, sp.Function):
            found.append(n)
            if n.args[0] != x:
                found.append(n.args[0])
    num, den = sp.fraction(sp.together(f))
    if den.has(x) and den != x:
        found.append(den)
    out: list[Any] = []
    for g in found:
        if g not in out and g != f:
            out.append(g)
    nonlinear = [g for g in out if linear_inner(g, x) is None]
    linear = [g for g in out if linear_inner(g, x) is not None]
    return sorted(nonlinear, key=sp.count_ops, reverse=True) + linear


def _rewrite_in_u(f: Any, x: Any, g: Any, u: Any) -> Any | None:
    dg = sp.diff(g, x)
    if dg == 0:
        return None
    ratio = sp.cancel(f / dg)
    for r in (ratio, sp.simplify(ratio)):
        h = r.subs(g, u)
        if not h.has(x):
            return h
    lin = linear_inner(g, x)
    if lin is not None:
        a, b = lin
        h = ratio.subs(x, (u - b) / a)
        if not h.has(x):
            return sp.expand(h)
    return None


MAX_U_CHOICES = 2


def u_substitution(f: Any, x: Any, symbols: tuple[Any, ...]) -> list[Chain]:
    """Up to ``MAX_U_CHOICES`` substitutions that work, each with a different u."""
    u = _fresh(symbols)
    found: list[Chain] = []
    tried: set[Any] = set()
    for allow_standard in (False, True):
        for g in _u_candidates(f, x):
            if g in tried or len(found) >= MAX_U_CHOICES:
                continue
            h = _rewrite_in_u(f, x, g, u)
            if h is None or sp.count_ops(h) >= sp.count_ops(f) + 2:
                continue
            try:
                inner, H = antiderivative(h, u, allow_standard=allow_standard)
            except Unsupported:
                continue
            tried.add(g)
            found.append(_u_chain(f, x, g, u, h, inner, H))
    return found


def _u_chain(f: Any, x: Any, g: Any, u: Any, h: Any, inner: list[Step], H: Any) -> Chain:
    dg = sp.diff(g, x)
    steps = [
        Step(
            "Substitute",
            "Pick u so that its derivative (up to a constant) is also in the integrand.",
            relation="note",
            note=rf"{latex(u)} = {latex(g)}, \quad d{latex(u)} = {latex(dg)}\,d{latex(x)}",
            claims=((D(g, x), dg),),
        ),
        Step(
            "Rewrite in u",
            rf"Replace every ${latex(x)}$-expression with $u$, and $d{latex(x)}$ with $du$.",
            sp.Integral(h, u),
        ),
    ]
    steps.extend(inner)
    cut = len(steps)
    back = H.subs(u, g)
    steps.append(Step("Substitute back", f"Put u = {latex(g)} back in.", back))
    tidy = simplest(back)
    if tidy != back:
        steps.append(Step("Simplify", "Tidy the answer.", tidy))
    return Chain(steps, steps[-1].state, {u: g}, cut)


# -- integration by parts ------------------------------------------------------------

MAX_PARTS = 3


def _liate(e: Any, x: Any) -> int:
    if isinstance(e, sp.log):
        return 0
    if isinstance(e, (sp.asin, sp.acos, sp.atan, sp.acot, sp.asec, sp.acsc)):
        return 1
    if e.is_polynomial(x):
        return 2
    if isinstance(e, (sp.sin, sp.cos, sp.tan, sp.sec, sp.csc, sp.cot)):
        return 3
    if isinstance(e, sp.exp) or (e.is_Pow and not e.base.has(x)):
        return 4
    return 5


def _choose_parts(g: Any, x: Any) -> tuple[Any, Any, Any] | None:
    """(c, u, dv) for g = c·u·dv by LIATE, or None."""
    c, core = g.as_independent(x, as_Add=False)
    factors = [a for a in sp.Mul.make_args(core) if a.has(x)]
    if len(factors) == 1:
        (only,) = factors
        if _liate(only, x) <= 1:
            return c, only, sp.Integer(1)
        base, exp = only.as_base_exp()
        if isinstance(base, sp.log) and exp.is_Integer and exp > 1:
            return c, only, sp.Integer(1)
        return None
    factors.sort(key=lambda a: (_liate(a, x), -sp.count_ops(a)))
    u, rest = factors[0], sp.Mul(*factors[1:])
    if _liate(u, x) > 3:
        return None
    return c, u, rest


def by_parts(f: Any, x: Any, symbols: tuple[Any, ...]) -> Chain | None:
    top = sp.Integral(f, x)
    state: Any = top
    steps: list[Step] = []
    for depth in range(MAX_PARTS + 1):
        integrals = [n for n in sp.preorder_traversal(state) if isinstance(n, sp.Integral)]
        if not integrals:
            break
        if len(integrals) != 1:
            return None
        (j,) = integrals
        g = j.function
        ratio = sp.cancel(g / f) if depth else None
        if ratio is not None and ratio.is_number:
            return _solve_cyclic(state, j, ratio, top, steps)
        if depth:
            try:
                inner, _ = antiderivative(g, x)
            except Unsupported:
                inner = []
            if inner:
                steps.extend(
                    Step(s.rule, s.why, state.subs(j, s.state), s.relation, s.note, s.claims)
                    for s in inner
                )
                state = steps[-1].state
                continue
        if depth == MAX_PARTS:
            return None
        chosen = _choose_parts(g, x)
        if chosen is None:
            return None
        c, u, dv = chosen
        try:
            _, v = antiderivative(dv, x)
        except Unsupported:
            return None
        v = simplest(v)
        du = sp.diff(u, x)
        new = sp.cancel(v * du) if (v * du).is_rational_function(x) else sp.expand(v * du)
        steps.append(
            Step(
                "Choose u and dv" + (" again" if depth else ""),
                "LIATE: pick u as the factor that gets simpler when differentiated "
                "(logs, inverse trig, then powers of x), and dv as the rest.",
                relation="note",
                note=rf"u = {latex(u)},\ dv = {latex(dv)}\,d{latex(x)} \;\Rightarrow\; "
                rf"du = {latex(du)}\,d{latex(x)},\ v = {latex(v)}",
                claims=((D(u, x), du), (D(v, x), dv)),
            )
        )
        replaced = c * (u * v - sp.Integral(new, x))
        state = state.subs(j, replaced)
        steps.append(Step("Integration by parts", r"$\int u\,dv = uv - \int v\,du$.", state))
    if state.has(sp.Integral) or not steps:
        return None
    tidy = simplest(state)
    if tidy != state:
        steps.append(Step("Simplify", "Tidy the answer.", tidy))
    return Chain(steps, steps[-1].state)


def _solve_cyclic(state: Any, j: Any, ratio: Any, top: Any, steps: list[Step]) -> Chain | None:
    i_sym = sp.Symbol("I")
    st = sp.expand(state.subs(j, ratio * i_sym))
    m = st.coeff(i_sym)
    rest = sp.expand(st - m * i_sym)
    if m == 1 or rest.has(i_sym):
        return None
    solved = simplest(rest / (1 - m))
    steps.append(
        Step(
            "Solve for the integral",
            "The original integral came back. Call it I, move it to one side and divide.",
            solved,
            note=rf"I = {latex(rest)} {'+' if m > 0 else '-'} {latex(abs(m))} I",
        )
    )
    return Chain(steps, solved)


# -- partial fractions ---------------------------------------------------------------


def partial_fractions(f: Any, x: Any, symbols: tuple[Any, ...]) -> Chain | None:
    if not f.is_rational_function(x):
        return None
    f = sp.cancel(f)
    num, den = sp.fraction(f)
    if sp.degree(den, x) < 2:
        return None
    pieces = sp.apart(f, x)
    if pieces == f or len(sp.Add.make_args(pieces)) < 2:
        return None
    steps: list[Step] = []
    if sp.degree(num, x) >= sp.degree(den, x):
        q, r = sp.div(num, den, x)
        steps.append(
            Step(
                "Polynomial division",
                "The top's degree is at least the bottom's, so divide first.",
                sp.Integral(q + r / den, x),
            )
        )
    factored = sp.factor(den)
    steps.append(
        Step(
            "Factor the denominator",
            "The factors of the bottom decide the shape of the partial fractions.",
            relation="note",
            note=rf"{latex(den)} = {latex(factored)}",
            claims=((den, factored),),
        )
    )
    steps.append(
        Step(
            "Partial fractions",
            "Split into simple fractions, one per factor (one per power for repeated factors).",
            sp.Integral(pieces, x),
        )
    )
    inner, answer = antiderivative(pieces, x, allow_standard=True, allow_expand=False)
    steps.extend(inner)
    return Chain(steps, answer)


# -- trig identities -----------------------------------------------------------------

TRIG = (sp.sin, sp.cos)


def _power_reduce(e: Any) -> Any:
    def is_target(n: Any) -> bool:
        return (
            n.is_Pow
            and n.exp.is_Integer
            and n.exp >= 2
            and n.exp % 2 == 0
            and isinstance(n.base, (sp.sin, sp.cos, sp.tan, sp.cot))
        )

    def reduce(n: Any) -> Any:
        b, k = n.base, n.exp // 2
        g = b.args[0]
        sq = {
            sp.sin: (1 - sp.cos(2 * g)) / 2,
            sp.cos: (1 + sp.cos(2 * g)) / 2,
            sp.tan: sp.sec(g) ** 2 - 1,
            sp.cot: sp.csc(g) ** 2 - 1,
        }[type(b)]
        return sq**k

    return e.replace(is_target, reduce)


def _product_to_sum(e: Any) -> Any:
    def is_target(n: Any) -> bool:
        if not n.is_Mul:
            return False
        trig = [a for a in n.args if isinstance(a, TRIG)]
        return len(trig) == 2

    def rewrite(n: Any) -> Any:
        trig = [a for a in n.args if isinstance(a, TRIG)]
        rest = sp.Mul(*[a for a in n.args if a not in trig])
        p, q = trig
        a, b = p.args[0], q.args[0]
        if isinstance(p, sp.cos) and isinstance(q, sp.sin):
            p, q, a, b = q, p, b, a
        if isinstance(p, sp.sin) and isinstance(q, sp.cos):
            out = (sp.sin(a + b) + sp.sin(a - b)) / 2
        elif isinstance(p, sp.sin):
            out = (sp.cos(a - b) - sp.cos(a + b)) / 2
        else:
            out = (sp.cos(a - b) + sp.cos(a + b)) / 2
        return rest * out

    return e.replace(is_target, rewrite)


def trig_identities(f: Any, x: Any, symbols: tuple[Any, ...]) -> Chain | None:
    if not f.has(*TRIG, sp.tan, sp.cot):
        return None
    steps: list[Step] = []
    current = f
    for _ in range(3):
        for name, why, rewrite in (
            (
                "Power-reduction identity",
                r"$\sin^2\theta = \frac{1 - \cos 2\theta}{2}$, "
                r"$\cos^2\theta = \frac{1 + \cos 2\theta}{2}$, $\tan^2\theta = \sec^2\theta - 1$.",
                _power_reduce,
            ),
            (
                "Product-to-sum identity",
                r"$\sin A \cos B = \frac{\sin(A+B) + \sin(A-B)}{2}$ and similar.",
                _product_to_sum,
            ),
        ):
            new = sp.expand(rewrite(current))
            if new != current:
                steps.append(Step(name, why, sp.Integral(new, x)))
                current = new
        try:
            inner, answer = antiderivative(current, x, allow_expand=False)
        except Unsupported:
            continue
        if not steps:
            return None
        steps.extend(inner)
        return Chain(steps, answer)
    return _odd_power(f, x, symbols)


def _odd_power(f: Any, x: Any, symbols: tuple[Any, ...]) -> Chain | None:
    """sin^(2k+1) · cos^m: keep one sin, turn the rest into cosines, then u = cos."""
    c, core = f.as_independent(x, as_Add=False)
    powers: dict[type, tuple[Any, int]] = {}
    for a in sp.Mul.make_args(core):
        base, exp = a.as_base_exp()
        if not (isinstance(base, TRIG) and exp.is_Integer and exp > 0):
            return None
        powers[type(base)] = (base, int(exp))
    for odd_t, other_t in ((sp.sin, sp.cos), (sp.cos, sp.sin)):
        if odd_t in powers and powers[odd_t][1] % 2 == 1 and powers[odd_t][1] > 1:
            base, n = powers[odd_t]
            g = base.args[0]
            other = other_t(g)
            m = powers.get(other_t, (other, 0))[1]
            rewritten = c * base * (1 - other**2) ** ((n - 1) // 2) * other**m
            step = Step(
                "Pythagorean identity",
                r"Keep one odd factor and use $\sin^2\theta + \cos^2\theta = 1$ on the rest.",
                sp.Integral(rewritten, x),
            )
            u = _fresh(symbols)
            h = _rewrite_in_u(rewritten, x, other, u)
            if h is None:
                return None
            h = sp.expand(h)
            try:
                inner, H = antiderivative(h, u)
            except Unsupported:
                return None
            sub = _u_chain(rewritten, x, other, u, h, inner, H)
            sub.steps.insert(0, step)
            sub.cut = (sub.cut or 0) + 1
            return sub
    return None


# -- trig substitution ---------------------------------------------------------------


def _radical(f: Any, x: Any) -> tuple[str, Any, Any] | None:
    """('a2-x2' | 'a2+x2' | 'x2-a2', a, the sqrt node) for the one sqrt(±x² ± a²) in f."""
    roots = [
        n
        for n in sp.preorder_traversal(f)
        if n.is_Pow and n.exp in (sp.Rational(1, 2), sp.Rational(-1, 2)) and n.base.has(x)
    ]
    bases = {r.base for r in roots}
    if len(bases) != 1:
        return None
    (base,) = bases
    try:
        poly = sp.Poly(base, x)
    except sp.PolynomialError:
        return None
    if poly.degree() != 2:
        return None
    c2, c1, c0 = poly.all_coeffs()
    if c1 != 0 or not c0.is_number or c0 == 0 or c2 not in (1, -1):
        return None
    if c2 == -1 and c0 > 0:
        return "a2-x2", sp.sqrt(c0), base
    if c2 == 1 and c0 > 0:
        return "a2+x2", sp.sqrt(c0), base
    if c2 == 1 and c0 < 0:
        return "x2-a2", sp.sqrt(-c0), base
    return None


def trig_substitution(f: Any, x: Any, symbols: tuple[Any, ...]) -> Chain | None:
    found = _radical(f, x)
    if found is None:
        return None
    shape, a, base = found
    t = THETA
    x_of_t, root, back = {
        "a2-x2": (a * sp.sin(t), a * sp.cos(t), sp.asin(x / a)),
        "a2+x2": (a * sp.tan(t), a * sp.sec(t), sp.atan(x / a)),
        "x2-a2": (a * sp.sec(t), a * sp.tan(t), sp.asec(x / a)),
    }[shape]
    dx = sp.diff(x_of_t, t)
    h = f.subs(sp.sqrt(base), root).subs(x, x_of_t) * dx
    h = sp.trigsimp(sp.expand(h))
    if h.has(x):
        return None
    steps = [
        Step(
            "Trig substitution",
            {
                "a2-x2": r"$\sqrt{a^2 - x^2}$: let $x = a\sin\theta$, since $1 - \sin^2 = \cos^2$.",
                "a2+x2": r"$\sqrt{a^2 + x^2}$: let $x = a\tan\theta$, since $1 + \tan^2 = \sec^2$.",
                "x2-a2": r"$\sqrt{x^2 - a^2}$: let $x = a\sec\theta$, since $\sec^2 - 1 = \tan^2$.",
            }[shape],
            relation="note",
            note=rf"{latex(x)} = {latex(x_of_t)},\quad d{latex(x)} = {latex(dx)}\,d\theta,\quad "
            rf"\sqrt{{{latex(base)}}} = {latex(root)}",
            claims=((D(x_of_t, t), dx),),
        ),
        Step(
            "Rewrite in θ",
            "Substitute and simplify with the Pythagorean identity.",
            sp.Integral(h, t),
        ),
    ]
    inner_chain: Chain | None = None
    for builder in (basic, trig_identities):
        try:
            inner_chain = builder(h, t, symbols)
        except Unsupported:
            inner_chain = None
        if inner_chain is not None:
            break
    if inner_chain is None:
        try:
            inner, H = antiderivative(h, t, allow_standard=True)
        except Unsupported:
            return None
    else:
        inner, H = inner_chain.steps, inner_chain.answer
    steps.extend(inner)
    cut = len(steps)
    answer = sp.simplify(H.subs(t, back))
    steps.append(
        Step(
            "Substitute back",
            rf"$\theta = {latex(back)}$; a right triangle turns trig of $\theta$ back into x.",
            answer,
        )
    )
    return Chain(steps, answer, {t: back}, cut)


# -- definite integrals ----------------------------------------------------------------


def _definite_state(state: Any, x: Any, bounds: dict[Any, tuple[Any, Any]]) -> Any:
    def bound(n: Any) -> Any:
        (v,) = n.variables
        lo, hi = bounds[v]
        return sp.Integral(n.function, (v, lo, hi))

    s = state.replace(lambda n: isinstance(n, sp.Integral) and len(n.limits[0]) == 1, bound)
    with_int = [t for t in sp.Add.make_args(s) if t.has(sp.Integral)]
    without = sp.Add(*[t for t in sp.Add.make_args(s) if not t.has(sp.Integral)])
    if without == 0:
        return s
    vs = [v for v in bounds if without.has(v)] or [x]
    if len(vs) > 1:
        raise Unsupported("mixed variables")
    (v,) = vs
    lo, hi = bounds[v]
    return sp.Add(Evaluated(without, v, lo, hi), *with_int)


def _definite(chain: Chain, x: Any, lo: Any, hi: Any) -> tuple[list[Step], Any]:
    bounds = {x: (lo, hi)}
    for u, g in chain.subs.items():
        bounds[u] = (simplest(g.subs(x, lo)), simplest(g.subs(x, hi)))
    cut = chain.cut if chain.cut is not None else len(chain.steps)
    steps: list[Step] = []
    for s in chain.steps[:cut]:
        if s.relation == "note":
            steps.append(s)
            if s.rule in ("Substitute", "Trig substitution") and chain.subs:
                (u,) = chain.subs
                ulo, uhi = bounds[u]
                steps.append(
                    Step(
                        "Change the bounds",
                        "Convert the bounds too, so there's no need to substitute back.",
                        relation="note",
                        note=rf"{latex(x)} = {latex(lo)} \Rightarrow "
                        rf"{latex(u)} = {latex(ulo)},\quad "
                        rf"{latex(x)} = {latex(hi)} \Rightarrow {latex(u)} = {latex(uhi)}",
                    )
                )
            continue
        new = Step(s.rule, s.why, _definite_state(s.state, x, bounds), s.relation, s.note, s.claims)
        steps.append(new)
    last = steps[-1].state
    total = simplest(last.doit())
    steps.append(Step("Evaluate", "Upper bound minus lower bound.", total))
    return steps, total


# -- methods -------------------------------------------------------------------------

INFO: dict[str, tuple[str, str]] = {
    "basic": ("Basic rules", "A sum of powers and standard functions: integrate term by term."),
    "u_substitution": ("u-substitution", "Some inner expression's derivative is also a factor."),
    "by_parts": ("Integration by parts", "A product like x·eˣ, x·sin x or ln x on its own."),
    "partial_fractions": (
        "Partial fractions",
        "A fraction of polynomials with a factorable bottom.",
    ),
    "trig_identities": ("Trig identities", "Powers or products of sin and cos."),
    "trig_substitution": (
        "Trig substitution",
        r"A $\sqrt{a^2 - x^2}$, $\sqrt{a^2 + x^2}$ or $\sqrt{x^2 - a^2}$.",
    ),
}


def _method(
    builder_id: str, builder: Callable[..., Chain | list[Chain] | None]
) -> Callable[[Problem], list[Method]]:
    def generate(p: Problem) -> list[Method]:
        integral = p.obj
        x = p.var
        (limits,) = integral.limits
        found = builder(integral.function, x, p.symbols)
        chains = found if isinstance(found, list) else [found] if found is not None else []
        name, when = INFO[builder_id]
        out = []
        for k, chain in enumerate(c for c in chains if c.steps):
            mid, mname = builder_id, name
            if len(chains) > 1:
                ((u, g),) = chain.subs.items()
                mid = f"{builder_id}_{k + 1}"
                mname = rf"{name}, ${latex(u)} = {latex(g)}$"
            if len(limits) == 3:
                _, lo, hi = limits
                steps, answer = _definite(chain, x, lo, hi)
            else:
                steps, answer = chain.steps, chain.answer
            out.append(Method(mid, mname, when, integral, steps, answer, dict(chain.subs)))
        return out

    generate.__name__ = builder_id
    return generate


METHODS = [
    _method("basic", basic),
    _method("u_substitution", u_substitution),
    _method("by_parts", by_parts),
    _method("partial_fractions", partial_fractions),
    _method("trig_identities", trig_identities),
    _method("trig_substitution", trig_substitution),
]

__all__ = ["METHODS", "table_integral"]

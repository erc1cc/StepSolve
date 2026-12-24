"""The verifier is the safety net: these build wrong methods on purpose and check
that every one is rejected, and that right-but-different ones are accepted."""

from __future__ import annotations

from typing import Any

import pytest
import sympy as sp
from hypothesis import given, settings
from hypothesis import strategies as st

from stepsolve_core import parse
from stepsolve_core.solve import calculus
from stepsolve_core.solve.calculus import D
from stepsolve_core.solve.engine import build_problem, reference, run
from stepsolve_core.solve.model import Aug, Disj, Method, SolSet, Step
from stepsolve_core.solve.verify import DIFFERENT, EQUAL, UNKNOWN, Verifier, equivalent

x = sp.Symbol("x", real=True)
u = sp.Symbol("u", real=True)


def verify(src: str, steps: list[Step], answer: object, subs: dict[Any, Any] | None = None) -> bool:
    p = build_problem(parse(src))
    m = Method("test", "test", "test", p.obj, steps, answer, subs or {})
    return Verifier(p, reference(p)).verify(m).ok


# -- equivalence -----------------------------------------------------------------------


def test_equivalent_basics() -> None:
    assert equivalent(x**2 - 1, (x - 1) * (x + 1))[0] == EQUAL
    assert equivalent(sp.sin(x) ** 2 + sp.cos(x) ** 2, sp.Integer(1))[0] == EQUAL
    assert equivalent(sp.Abs(x), x)[0] == DIFFERENT  # differs for x < 0
    assert equivalent(sp.sqrt(x**2), x)[0] == DIFFERENT
    assert equivalent(x + 1e-9, x)[0] == DIFFERENT
    assert equivalent(sp.log(x - 10), sp.log(x - 10) + 0)[0] == EQUAL
    assert equivalent(sp.log(x - 40), sp.log(2 * x - 80) - sp.log(2))[0] == EQUAL
    assert equivalent(sp.I, -sp.I)[0] == DIFFERENT


def test_equivalent_never_guesses_outside_the_domain() -> None:
    # Real only for x > 1000: no sample point lands there, so it must not say "equal".
    assert equivalent(sp.sqrt(x - 1000), sp.sqrt(x - 1000) + 1)[0] in (DIFFERENT, UNKNOWN)


# -- wrong steps are rejected ---------------------------------------------------------


def test_wrong_derivative_step() -> None:
    src = r"\frac{d}{dx} x^2"
    assert verify(src, [Step("Power rule", "", 2 * x)], 2 * x)
    assert not verify(src, [Step("Power rule", "", 3 * x)], 3 * x)
    # right answer, wrong middle step
    assert not verify(src, [Step("a", "", x), Step("b", "", 2 * x)], 2 * x)


def test_antiderivatives_up_to_a_constant() -> None:
    src = r"\int 2x\,dx"
    assert verify(src, [Step("Power rule", "", x**2 + 5)], x**2 + 5)
    assert not verify(src, [Step("Power rule", "", x**2 / 2)], x**2 / 2)


def test_bad_substitution_claim() -> None:
    src = r"\int 2x\cos(x^2)\,dx"
    good = [
        Step("Substitute", "", relation="note", claims=((D(x**2, x), 2 * x),)),
        Step("Rewrite", "", sp.Integral(sp.cos(u), u)),
        Step("Integrate", "", sp.sin(u)),
        Step("Back", "", sp.sin(x**2)),
    ]
    assert verify(src, good, sp.sin(x**2), {u: x**2})
    bad_claim = [Step("Substitute", "", relation="note", claims=((D(x**2, x), x),)), *good[1:]]
    assert not verify(src, bad_claim, sp.sin(x**2), {u: x**2})
    # forgetting the 2x when rewriting: ∫cos(u) du with u = x² is not ∫cos(x²) dx
    assert not verify(r"\int \cos(x^2)\,dx", good[1:], sp.sin(x**2), {u: x**2})


def test_squaring_must_be_marked_and_filtered() -> None:
    src = r"\sqrt{x+1} = x - 1"

    def eq(a: Any, b: Any) -> Any:
        return sp.Eq(a, b, evaluate=False)

    squared = eq(x + 1, (x - 1) ** 2)
    final_wrong = SolSet(x, (sp.Integer(0), sp.Integer(3)))
    final = SolSet(x, (sp.Integer(3),))
    # squaring claimed as an equivalence: rejected
    assert not verify(src, [Step("Square", "", squared), Step("s", "", final)], final)
    # marked as "implies" but the extra root is kept: rejected at the answer
    steps = [Step("Square", "", squared, relation="implies"), Step("s", "", final_wrong)]
    assert not verify(src, steps, final_wrong)
    # implies, then a filter step: accepted
    steps = [
        Step("Square", "", squared, relation="implies"),
        Step("Candidates", "", final_wrong),
        Step("Check", "", final, relation="filter"),
    ]
    assert verify(src, steps, final)
    # a filter that throws out a real solution: rejected
    steps[-1] = Step("Check", "", SolSet(x, ()), relation="filter")
    assert not verify(src, steps, SolSet(x, ()))


def test_dropped_solution_is_rejected() -> None:
    src = "x^2 = 4"
    wrong = Disj((sp.Eq(x, 2, evaluate=False),))
    assert not verify(src, [Step("Root", "", wrong)], SolSet(x, (sp.Integer(2),)))


def test_wrong_row_operation() -> None:
    src = r"\operatorname{rref}\begin{pmatrix}1&2\\3&4\end{pmatrix}"
    p = build_problem(parse(src))
    m = sp.Matrix([[1, 2], [3, 4]])
    good = sp.Matrix([[1, 2], [0, -2]])
    rref = sp.eye(2)
    ok = Method(
        "t",
        "t",
        "t",
        m,
        [Step("op", "", good, "row_equiv"), Step("op", "", rref, "row_equiv")],
        rref,
    )
    assert Verifier(p, reference(p)).verify(ok).ok
    # rank-dropping "row operation" is caught
    singular = sp.Matrix([[1, 2], [2, 4]])
    nope = Method("t", "t", "t", m, [Step("op", "", singular, "row_equiv")], rref)
    assert not Verifier(p, reference(p)).verify(nope).ok


def test_augmented_matrix_must_match_the_system() -> None:
    src = "x+y=3, x-y=1"
    right = Aug(sp.Matrix([[1, 1, 3], [1, -1, 1]]), 2)
    wrong = Aug(sp.Matrix([[1, 1, 3], [1, -1, 2]]), 2)
    p = build_problem(parse(src))
    ref = reference(p)
    v = Verifier(p, ref)
    assert v.verify(Method("t", "t", "t", p.obj, [Step("aug", "", right)], ref)).ok
    assert not v.verify(Method("t", "t", "t", p.obj, [Step("aug", "", wrong)], ref)).ok


def test_limit_rewrites_must_keep_the_function() -> None:
    src = r"\lim_{x\to 1} (x + 1)"

    def lim(f: Any) -> Any:
        return sp.Limit(f, x, 1, dir="+-")

    # x + 1 -> 2x has the same limit at 1 but is a different function
    assert verify(src, [Step("Rewrite", "", lim(2 * x))], sp.Integer(2))  # value only
    assert not verify(src, [Step("Rewrite", "", lim(2 * x), relation="inner")], sp.Integer(2))


# -- the checker is load-bearing -------------------------------------------------------


def test_a_broken_rule_never_reaches_the_student(monkeypatch: pytest.MonkeyPatch) -> None:
    real = calculus.apply_rule

    def broken(f: Any, var: Any, style: Any) -> tuple[str, Any]:
        if f.is_Pow and f.base == var and not f.exp.has(var):
            return "Power rule", f.exp * var**f.exp  # wrong: should be n x^(n-1)
        return real(f, var, style)

    monkeypatch.setattr(calculus, "apply_rule", broken)
    result = run(build_problem(parse(r"\frac{d}{dx} (x^3 + \sin x)")))
    ids = [m.id for m, _ in result.methods]
    assert "basic_rules" not in ids
    assert any("basic_rules" in r["id"] for r in result.rejected)
    assert ids  # something correct still reaches the student (limit definition or direct)


# -- properties -------------------------------------------------------------------------

coeffs = st.lists(st.integers(-9, 9), min_size=2, max_size=5).filter(lambda c: any(c[1:]))


def _poly(cs: list[int]) -> sp.Expr:
    return sum(c * x**k for k, c in enumerate(cs))


def _tex(e: sp.Expr) -> str:
    from stepsolve_core.solve.render import latex

    return latex(e)


@settings(max_examples=40, deadline=None)
@given(coeffs)
def test_polynomial_derivatives_and_integrals_verify(cs: list[int]) -> None:
    f = _poly(cs)
    d = run(build_problem(parse(rf"\frac{{d}}{{dx}} ({_tex(f)})")))
    assert "basic_rules" in [m.id for m, _ in d.methods] or d.methods[0][0].id in (
        "chain_rule",
        "product_rule",
        "simplify_first",
    )
    for m, _ in d.methods:
        assert sp.expand(m.answer - sp.diff(f, x)) == 0
    i = run(build_problem(parse(rf"\int {_tex(f)} \, dx")))
    assert "basic" in [m.id for m, _ in i.methods]
    for m, _ in i.methods:
        assert sp.expand(sp.diff(m.answer, x) - f) == 0


@settings(max_examples=30, deadline=None)
@given(st.lists(st.integers(-6, 6), min_size=2, max_size=3, unique=True))
def test_factorable_equations(roots: list[int]) -> None:
    f = sp.expand(sp.prod([x - r for r in roots]))
    result = run(build_problem(parse(f"{_tex(f)} = 0")))
    ids = [m.id for m, _ in result.methods]
    assert "factoring" in ids
    for m, _ in result.methods:
        assert sorted(m.answer.values) == sorted(roots)

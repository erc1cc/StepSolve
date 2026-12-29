"""Property tests: the canonical form must not care how a problem was written,
and must never change what the problem means."""

from __future__ import annotations

import cmath
import contextlib
import random
from typing import Any

import sympy as sp
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from stepsolve_core import ParseError, canonicalize, parse
from stepsolve_core.canonical import rename
from stepsolve_core.latex import Style, to_latex
from stepsolve_core.to_sympy import Converter
from stepsolve_core.tree import NEG_ONE, ONE, Add, Expr, Func, Mul, Pow, Sym, children

from .strategies import VARS, problems, scalar_exprs, styles

SETTINGS = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


def shuffle_commutative(e: Expr, rng: random.Random) -> Expr:
    """Reorder the arguments of every sum and product (scalar trees only)."""
    match e:
        case Add(args) | Mul(args):
            new = [shuffle_commutative(a, rng) for a in args]
            rng.shuffle(new)
            return type(e)(tuple(new))
        case Pow(b, x):
            return Pow(shuffle_commutative(b, rng), shuffle_commutative(x, rng))
        case Func(name, args):
            return Func(name, tuple(shuffle_commutative(a, rng) for a in args))
    if children(e):
        return e  # binders and equations: leave the outer shape alone
    return e


@SETTINGS
@given(problems, styles)
@example(  # -(1+x) x: the sign belongs to the whole product, not to the bracket
    Mul((NEG_ONE, Add((ONE, Sym("x"))), Sym("x"))),
    Style(times=" ", use_frac=False, sqrt=False, spaced=False, left_right=False),
)
def test_printing_any_style_then_parsing_gives_the_same_canonical_form(
    e: Expr, style: Style
) -> None:
    text = to_latex(e, style)
    assert canonicalize(parse(text)).key == canonicalize(e).key, text


@SETTINGS
@given(problems, st.permutations(VARS))
def test_renaming_variables_gives_the_same_hash(e: Expr, perm: list[str]) -> None:
    mapping = dict(zip(VARS, perm, strict=True))
    renamed = rename(e, lambda n: mapping.get(n, n))
    assert canonicalize(renamed).hash == canonicalize(e).hash


@SETTINGS
@given(scalar_exprs, st.randoms(use_true_random=False))
def test_reordering_terms_and_factors_gives_the_same_hash(e: Expr, rng: random.Random) -> None:
    assert canonicalize(shuffle_commutative(e, rng)).hash == canonicalize(e).hash


@SETTINGS
@given(problems)
def test_canonicalizing_twice_changes_nothing(e: Expr) -> None:
    once = canonicalize(e)
    assert canonicalize(once.tree).key == once.key


def _evaluate(expr: Any, conv: Converter, point: dict[str, float]) -> complex | None:
    subs = {conv.symbol(name): sp.Float(value) for name, value in point.items()}
    try:
        value = complex(sp.N(expr.subs(subs)))
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    if not (cmath.isfinite(value)):
        return None
    return value


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(scalar_exprs, st.lists(st.floats(0.3, 2.5), min_size=len(VARS), max_size=len(VARS)))
def test_canonical_form_has_the_same_value(e: Expr, values: list[float]) -> None:
    c = canonicalize(e)
    back = rename(c.tree, lambda n: c.names.get(n, n))
    conv = Converter(real=False)  # the same Symbols for both sides
    point = dict(zip(VARS, values, strict=True))
    before = _evaluate(conv.convert(e), conv, point)
    after = _evaluate(conv.convert(back), conv, point)
    assume(before is not None and after is not None)
    assert before is not None and after is not None
    assert abs(before - after) <= 1e-7 * max(1.0, abs(before)), (e, c.key)


# Characters and fragments that show up in real input, glued together at random.
FRAGMENTS = [
    "x", "y", "2", "0.5", "+", "-", "*", "/", "^", "_", "(", ")", "{", "}", "[", "]", "|", ",",
    "=", "!", "'", "&", " ", r"\\", r"\frac", r"\sqrt", r"\int", r"\lim", r"\to", r"\sin",
    r"\ln", r"\log", r"\pi", r"\infty", r"\cdot", r"\left(", r"\right)", r"\,", "dx", "d",
    r"\begin{bmatrix}", r"\end{bmatrix}", r"\begin{vmatrix}", r"\end{vmatrix}", r"\det",
    r"\top", "T", "rref", "sin", "e", "∫", "π", "²", "√", "->", "**", r"\mathrm{d}",
    r"\operatorname{rref}", "\\", "%", "😀",
]  # fmt: skip


@settings(max_examples=2000, deadline=None)
@given(st.lists(st.sampled_from(FRAGMENTS), max_size=25).map("".join))
def test_parser_never_crashes(src: str) -> None:
    try:
        tree = parse(src)
    except ParseError:
        return
    canonicalize(tree)  # anything the parser accepts must canonicalize too


@settings(max_examples=500, deadline=None)
@given(st.text(max_size=40))
def test_parser_never_crashes_on_arbitrary_text(src: str) -> None:
    with contextlib.suppress(ParseError):
        canonicalize(parse(src))

"""Hypothesis strategies: random scalar expression trees and problems built from them."""

from __future__ import annotations

from fractions import Fraction

from hypothesis import strategies as st

from stepsolve_core.latex import Style
from stepsolve_core.tree import (
    Add,
    Const,
    Derivative,
    Eq,
    Expr,
    Func,
    Integral,
    Limit,
    Mul,
    Num,
    Pow,
    Sym,
)

VARS = ["x", "y", "t", "a", "theta", "x_1"]

numbers = st.one_of(
    st.integers(-6, 12).map(lambda n: Num(Fraction(n))),
    st.tuples(st.integers(-5, 5), st.integers(2, 6)).map(lambda p: Num(Fraction(*p))),
)
symbols = st.sampled_from(VARS).map(Sym)
constants = st.sampled_from(["e", "pi"]).map(Const)
atoms: st.SearchStrategy[Expr] = st.one_of(numbers, symbols, symbols, constants)

exponents = st.one_of(
    st.integers(-3, 4).map(lambda n: Num(Fraction(n))),
    st.just(Num(Fraction(1, 2))),
    symbols,
)


def _extend(children: st.SearchStrategy[Expr]) -> st.SearchStrategy[Expr]:
    return st.one_of(
        st.lists(children, min_size=2, max_size=3).map(lambda xs: Add(tuple(xs))),
        st.lists(children, min_size=2, max_size=3).map(lambda xs: Mul(tuple(xs))),
        st.tuples(children, exponents).map(lambda p: Pow(*p)),
        st.tuples(st.sampled_from(["sin", "cos", "atan", "abs", "log"]), children).map(
            lambda p: Func(p[0], (p[1],))
        ),
    )


scalar_exprs: st.SearchStrategy[Expr] = st.recursive(atoms, _extend, max_leaves=10)

integration_vars = st.sampled_from(["x", "t", "theta"])

problems: st.SearchStrategy[Expr] = st.one_of(
    scalar_exprs,
    st.tuples(scalar_exprs, integration_vars).map(lambda p: Integral(p[0], p[1])),
    st.tuples(scalar_exprs, integration_vars, numbers, numbers).map(lambda p: Integral(*p)),
    st.tuples(scalar_exprs, integration_vars, st.integers(1, 2)).map(lambda p: Derivative(*p)),
    st.tuples(scalar_exprs, integration_vars, numbers, st.sampled_from(["", "+", "-"])).map(
        lambda p: Limit(*p)
    ),
    st.tuples(scalar_exprs, scalar_exprs).map(lambda p: Eq(*p)),
)

styles = st.builds(
    Style,
    times=st.sampled_from([" ", r" \cdot ", " * ", r" \times "]),
    use_frac=st.booleans(),
    sqrt=st.booleans(),
    spaced=st.booleans(),
    left_right=st.booleans(),
)

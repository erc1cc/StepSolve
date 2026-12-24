from __future__ import annotations

import sympy as sp

from stepsolve_core import parse
from stepsolve_core.to_sympy import Converter, SympyMatrixOp, to_sympy

x = sp.Symbol("x", real=True)


def test_calculus_objects_stay_unevaluated() -> None:
    assert to_sympy(parse(r"\int_0^2 x^2\,dx")) == sp.Integral(x**2, (x, 0, 2))
    assert to_sympy(parse(r"\frac{d}{dx} \sin x")) == sp.Derivative(sp.sin(x), x)
    lim = to_sympy(parse(r"\lim_{x\to 0^+} \frac{1}{x}"))
    assert isinstance(lim, sp.Limit) and str(lim.args[3]) == "+"


def test_values_match_sympy() -> None:
    assert to_sympy(parse(r"\int_0^2 x^2\,dx")).doit() == sp.Rational(8, 3)
    assert to_sympy(parse(r"\lim_{x\to 0}\frac{\sin x}{x}")).doit() == 1
    assert to_sympy(parse(r"\log_2 8")).simplify() == 3
    assert to_sympy(parse(r"\log x")) == sp.log(x, 10)
    assert to_sympy(parse(r"\ln x")) == sp.log(x)


def test_matrices() -> None:
    m = sp.ImmutableMatrix([[1, 2], [3, 4]])
    assert to_sympy(parse(r"\det\begin{bmatrix}1&2\\3&4\end{bmatrix}")).doit() == -2
    assert to_sympy(parse(r"\begin{bmatrix}1&2\\3&4\end{bmatrix}^{-1}")).doit() == m.inv()
    assert to_sympy(parse(r"\begin{bmatrix}1&2\\3&4\end{bmatrix}^{T}")).doit() == m.T
    op = to_sympy(parse(r"\operatorname{rref}\begin{bmatrix}1&2\\3&4\end{bmatrix}"))
    assert isinstance(op, SympyMatrixOp) and op.op == "rref" and op.matrix == m


def test_one_converter_shares_symbols() -> None:
    conv = Converter()
    assert conv.convert(parse("x")) is conv.convert(parse("2x")).args[1]


def test_system_becomes_tuple_of_equations() -> None:
    eqs = to_sympy(parse("x+y=3, x-y=1"))
    assert isinstance(eqs, tuple) and len(eqs) == 2 and all(isinstance(q, sp.Eq) for q in eqs)

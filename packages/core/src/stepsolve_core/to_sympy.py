"""Expression tree -> SymPy objects, built node by node.

This is the only bridge to SymPy, and it never calls ``sympify`` or ``parse_expr``
(both run ``eval``). User text reaches SymPy only as objects we constructed.

Calculus objects (``Integral``, ``Derivative``, ``Limit``) and matrix operations
(``Determinant``, ``Inverse``, ``Transpose``) stay unevaluated: solving is the solver's
job (phase 3), which runs inside the sandboxed pool. Huge numeric powers and factorials
are also left unevaluated so building the object can never hang.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import sympy as sp

from stepsolve_core.tree import (
    Add,
    Const,
    Derivative,
    Eq,
    Expr,
    Func,
    Integral,
    Limit,
    Matrix,
    MatrixOp,
    Mul,
    Num,
    Pow,
    Sym,
    System,
    is_matrix_valued,
)

MAX_EAGER_EXPONENT = 1000
MAX_EAGER_FACTORIAL = 1000

_FUNCS: dict[str, Any] = {
    "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "sec": sp.sec, "csc": sp.csc, "cot": sp.cot,
    "asin": sp.asin, "acos": sp.acos, "atan": sp.atan,
    "asec": sp.asec, "acsc": sp.acsc, "acot": sp.acot,
    "sinh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh,
    "abs": sp.Abs,
}  # fmt: skip

_CONSTS: dict[str, Any] = {"e": sp.E, "pi": sp.pi, "oo": sp.oo}


@dataclass(frozen=True, slots=True)
class SympyMatrixOp:
    op: str
    matrix: Any


class Converter:
    """Converts trees using one shared symbol table, so every ``x`` is the same Symbol."""

    def __init__(self, real: bool = True) -> None:
        self.real = real
        self.symbols: dict[str, sp.Symbol] = {}

    def symbol(self, name: str) -> sp.Symbol:
        if name not in self.symbols:
            self.symbols[name] = sp.Symbol(name, real=True) if self.real else sp.Symbol(name)
        return self.symbols[name]

    def convert(self, e: Expr) -> Any:
        c = self.convert
        match e:
            case Num(v):
                return sp.Rational(v.numerator, v.denominator)
            case Sym(name):
                return self.symbol(name)
            case Const(name):
                return _CONSTS[name]
            case Add(args):
                return (
                    sp.Add(*[c(a) for a in args])
                    if not is_matrix_valued(e)
                    else _sum([c(a) for a in args])
                )
            case Mul(args):
                return _product([c(a) for a in args])
            case Pow(b, x):
                return self.power(b, x)
            case Func("log", (arg,)):
                return sp.log(c(arg))
            case Func("log", (arg, base)):
                return sp.log(c(arg), c(base))
            case Func("factorial", (arg,)):
                n = c(arg)
                eager = not (n.is_Integer and abs(n) > MAX_EAGER_FACTORIAL)
                return sp.factorial(n, evaluate=eager)
            case Func("det", (arg,)):
                return sp.Determinant(c(arg))
            case Func("transpose", (arg,)):
                return sp.Transpose(c(arg))
            case Func(name, (arg,)) if name in _FUNCS:
                return _FUNCS[name](c(arg))
            case Matrix(rows):
                return sp.ImmutableMatrix([[c(x) for x in r] for r in rows])
            case Integral(body, var, lo, hi):
                v = self.symbol(var)
                if lo is None or hi is None:
                    return sp.Integral(c(body), v)
                return sp.Integral(c(body), (v, c(lo), c(hi)))
            case Derivative(body, var, order):
                return sp.Derivative(c(body), (self.symbol(var), order))
            case Limit(body, var, point, side):
                return sp.Limit(c(body), self.symbol(var), c(point), dir=side or "+-")
            case Eq(lhs, rhs):
                return sp.Eq(c(lhs), c(rhs), evaluate=False)
            case System(eqs):
                return tuple(c(q) for q in eqs)
            case MatrixOp(op, arg):
                return SympyMatrixOp(op, c(arg))
        raise TypeError(f"can't convert {e!r}")

    def power(self, b: Expr, x: Expr) -> Any:
        base, exp = self.convert(b), self.convert(x)
        if is_matrix_valued(b):
            if isinstance(x, Num) and x.value == -1:
                return sp.Inverse(base)
            return sp.MatPow(base, exp)
        if isinstance(x, Num) and isinstance(b, Num) and abs(x.value) > MAX_EAGER_EXPONENT:
            return sp.Pow(base, exp, evaluate=False)
        if exp.is_Number and abs(exp) > MAX_EAGER_EXPONENT and not base.is_Symbol:
            return sp.Pow(base, exp, evaluate=False)
        return sp.Pow(base, exp)


def _sum(items: list[Any]) -> Any:
    total = items[0]
    for x in items[1:]:
        total = total + x
    return total


def _product(items: list[Any]) -> Any:
    total = items[0]
    for x in items[1:]:
        total = total * x
    return total


def to_sympy(e: Expr, real: bool = True) -> Any:
    return Converter(real).convert(e)

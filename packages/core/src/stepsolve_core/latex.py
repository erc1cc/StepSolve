"""Expression tree -> LaTeX that ``parse`` reads back to the same tree.

Phase 3 uses this to render solution steps for KaTeX. The ``Style`` knobs exist for the
property tests, which print one tree many ways and check every version canonicalizes the same.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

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
)

GREEK_NAMES = {
    "alpha", "beta", "gamma", "delta", "epsilon", "theta", "lambda", "mu", "phi", "sigma",
    "omega", "tau", "rho", "psi", "chi", "eta", "zeta", "kappa", "nu", "xi", "pi_",
}  # fmt: skip

FUNC_LATEX = {
    "sin": r"\sin", "cos": r"\cos", "tan": r"\tan", "sec": r"\sec", "csc": r"\csc",
    "cot": r"\cot", "asin": r"\arcsin", "acos": r"\arccos", "atan": r"\arctan",
    "asec": r"\operatorname{arcsec}", "acsc": r"\operatorname{arccsc}",
    "acot": r"\operatorname{arccot}", "sinh": r"\sinh", "cosh": r"\cosh", "tanh": r"\tanh",
}  # fmt: skip

ADD, MUL, POW, ATOM = 1, 2, 3, 4


@dataclass(frozen=True)
class Style:
    times: str = " "  # " " (implicit), r" \cdot ", " * " or r" \times "
    use_frac: bool = True  # \frac{a}{b} vs a/(b)
    sqrt: bool = True  # \sqrt{x} vs x^{1/2}
    spaced: bool = True  # spaces around + and -
    left_right: bool = False  # \left( \right) vs ( )


DEFAULT = Style()


def to_latex(e: Expr, style: Style = DEFAULT) -> str:
    return _Printer(style).top(e)


class _Printer:
    def __init__(self, style: Style) -> None:
        self.s = style

    def paren(self, text: str) -> str:
        if self.s.left_right:
            return rf"\left({text}\right)"
        return f"({text})"

    def top(self, e: Expr) -> str:
        match e:
            case Eq(lhs, rhs):
                return f"{self.expr(lhs)} = {self.expr(rhs)}"
            case System(eqs):
                return ", ".join(self.top(q) for q in eqs)
            case MatrixOp(op, arg):
                return rf"\operatorname{{{op}}}{self.paren(self.expr(arg))}"
            case Derivative() | Limit():
                return self.operator(e)
        return self.expr(e)

    def wrap(self, e: Expr, min_prec: int) -> str:
        text, prec = self.render(e)
        return self.paren(text) if prec < min_prec else text

    def expr(self, e: Expr) -> str:
        return self.render(e)[0]

    def render(self, e: Expr) -> tuple[str, int]:
        match e:
            case Num(v):
                return self.number(v)
            case Sym(name):
                return self.symbol(name), ATOM
            case Const("e"):
                return "e", ATOM
            case Const("pi"):
                return r"\pi", ATOM
            case Const("oo"):
                return r"\infty", ATOM
            case Add(args):
                return self.add(args), ADD
            case Mul(args):
                return self.mul(args)
            case Pow(b, x):
                return self.power(b, x)
            case Func(name, args):
                return self.func(name, args), ATOM
            case Matrix(rows):
                body = r" \\ ".join(" & ".join(self.expr(x) for x in r) for r in rows)
                return rf"\begin{{bmatrix}} {body} \end{{bmatrix}}", ATOM
            case Integral(body, var, lo, hi):
                bounds = (
                    "" if lo is None or hi is None else f"_{{{self.expr(lo)}}}^{{{self.expr(hi)}}}"
                )
                return rf"\int{bounds} {self.expr(body)} \, d{self.symbol(var)}", ATOM
            case Derivative() | Limit():
                # These run to the end of their group, so they must be wrapped when nested.
                return self.paren(self.operator(e)), ATOM
            case Eq() | System() | MatrixOp():
                return self.top(e), ADD
        raise TypeError(f"can't print {e!r}")

    def operator(self, e: Expr) -> str:
        match e:
            case Derivative(body, var, order):
                v = self.symbol(var)
                top = "d" if order == 1 else f"d^{{{order}}}"
                bottom = f"d{v}" if order == 1 else f"d{v}^{{{order}}}"
                return rf"\frac{{{top}}}{{{bottom}}} {self.paren(self.expr(body))}"
            case Limit(body, var, point, side):
                mark = f"^{{{side}}}" if side else ""
                pt = self.expr(point)
                if mark:
                    pt = f"{{{pt}}}{mark}"
                return rf"\lim_{{{self.symbol(var)} \to {pt}}} {self.paren(self.expr(body))}"
        raise TypeError(f"not an operator: {e!r}")

    def number(self, v: Fraction) -> tuple[str, int]:
        if v.denominator == 1:
            return str(v.numerator), ATOM if v >= 0 else ADD
        sign = "-" if v < 0 else ""
        if self.s.use_frac:
            return (
                f"{sign}\\frac{{{abs(v.numerator)}}}{{{v.denominator}}}",
                ATOM if not sign else ADD,
            )
        return f"{sign}{abs(v.numerator)}/{v.denominator}", MUL if not sign else ADD

    def symbol(self, name: str) -> str:
        if name.startswith("_b"):  # canonical bound variable _bN
            return f"u_{{{name[2:]}}}"
        head = name.rstrip("0123456789")
        if head and head != name and "_" not in name:  # canonical free variable vN
            return f"{head}_{{{name[len(head) :]}}}"
        base, _, sub = name.partition("_")
        text = f"\\{base}" if base in GREEK_NAMES else base
        if sub:
            text += f"_{{{sub}}}"
        return text

    def add(self, args: tuple[Expr, ...]) -> str:
        plus, minus = (" + ", " - ") if self.s.spaced else ("+", "-")
        out = ""
        for i, a in enumerate(args):
            neg, mag = _split_negative(a)
            text = self.wrap(mag, MUL) if neg else self.wrap(a, ADD + 1)
            if i == 0:
                out = f"-{text}" if neg else text
            else:
                out += (minus if neg else plus) + text
        return out

    def mul(self, args: tuple[Expr, ...]) -> tuple[str, int]:
        neg, mag = _split_negative(Mul(args))
        if neg:
            inner = self.wrap(mag, MUL) if not isinstance(mag, Num) else self.number(mag.value)[0]
            return f"-{inner}", ADD
        factors = mag.args if isinstance(mag, Mul) else (mag,)
        num_parts = [f for f in factors if not _is_reciprocal(f)]
        den_parts = [f.base for f in factors if isinstance(f, Pow) and _is_reciprocal(f)]
        if den_parts and self.s.use_frac:
            top = self.product(num_parts) if num_parts else "1"
            bottom = self.product(den_parts)
            return rf"\frac{{{top}}}{{{bottom}}}", ATOM
        text = self.product(num_parts) if num_parts else "1"
        for d in den_parts:
            text += "/" + self.wrap(d, ATOM)
        return text, MUL

    def product(self, factors: list[Expr]) -> str:
        out = ""
        for i, f in enumerate(factors):
            text = self.wrap(f, MUL + 1)
            if i == 0:
                out = text
                continue
            sep = self.s.times
            # Implicit multiplication is only safe when the next factor can't merge with the last.
            if sep == " " and (_starts_with_digit(text) or text.startswith("-") or _is_abs(f)):
                sep = r" \cdot "
            out += sep + text
        return out

    def power(self, b: Expr, x: Expr) -> tuple[str, int]:
        if self.s.sqrt and x == Num(Fraction(1, 2)):
            return rf"\sqrt{{{self.expr(b)}}}", ATOM
        if isinstance(b, Func) and b.name in FUNC_LATEX:
            base = self.func(b.name, b.args)
        else:
            base = self.wrap(b, ATOM)
            if isinstance(b, Num) and (b.value < 0 or b.value.denominator != 1):
                base = self.paren(self.expr(b))
        return f"{base}^{{{self.expr(x)}}}", POW

    def func(self, name: str, args: tuple[Expr, ...]) -> str:
        match name, args:
            case "log", (a,):
                return rf"\ln{self.paren(self.expr(a))}"
            case "log", (a, Num(v)) if v == 10:
                return rf"\log{self.paren(self.expr(a))}"
            case "log", (a, base):
                return rf"\log_{{{self.expr(base)}}}{self.paren(self.expr(a))}"
            case "abs", (a,):
                return rf"\left|{self.expr(a)}\right|"
            case "factorial", (a,):
                return f"{self.wrap(a, ATOM)}!"
            case "det", (a,):
                return rf"\det{self.paren(self.expr(a))}"
            case "transpose", (a,):
                return f"{self.wrap(a, ATOM)}^{{T}}"
        return f"{FUNC_LATEX[name]}{self.paren(self.expr(args[0]))}"


def _split_negative(e: Expr) -> tuple[bool, Expr]:
    """``-3`` -> (True, 3); ``-2x`` -> (True, 2x); ``-x`` -> (True, x)."""
    if isinstance(e, Num) and e.value < 0:
        return True, Num(-e.value)
    if isinstance(e, Mul) and isinstance(e.args[0], Num) and e.args[0].value < 0:
        c = -e.args[0].value
        rest = e.args[1:]
        if c == 1:
            return True, rest[0] if len(rest) == 1 else Mul(rest)
        return True, Mul((Num(c), *rest))
    return False, e


def _is_reciprocal(f: Expr) -> bool:
    return isinstance(f, Pow) and f.exp == Num(Fraction(-1))


def _starts_with_digit(text: str) -> bool:
    return bool(text) and (text[0].isdigit() or text.startswith(r"\frac"))


def _is_abs(f: Expr) -> bool:
    return isinstance(f, Func) and f.name == "abs"

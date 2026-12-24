"""Recursive-descent parser: tokens -> expression tree.

Precedence, loosest first::

    system    := equation ((',' | '\\\\') equation)*
    equation  := expr ('=' expr)?
    expr      := term (('+' | '-') term)*
    term      := unary (('*' | '/') unary | <implicit> power)*
    unary     := ('-' | '+') unary | power
    power     := postfix ('^' exponent)*          right-associative
    postfix   := primary '!'*
    primary   := number | variable | constant | group | |expr| | \\frac | \\sqrt
               | function | \\int | \\lim | d/dx | matrix

Conventions (chosen to match how students and Desmos read input):

- ``1/2x`` is ``(1/2)·x``: ``/`` and implicit multiplication share one level, left to right.
- ``\\sin 2x`` is ``sin(2x)``; ``\\sin x \\cos x`` is ``sin(x)·cos(x)``.
- ``\\sin^2 x`` is ``(sin x)^2``; ``\\sin^{-1} x`` is ``arcsin x``.
- ``\\ln`` is the natural log; ``\\log`` without a base is base 10.
- ``e`` is always Euler's number.
- An operator with no closing token (``\\lim``, ``d/dx``) applies to the rest of its group,
  so ``\\lim_{x\\to 0} x + 1`` is ``lim(x + 1)``. ``\\int`` runs until its ``dx``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from fractions import Fraction

from stepsolve_core.errors import ParseError
from stepsolve_core.lexer import Token, tokenize
from stepsolve_core.tree import (
    NEG_ONE,
    ONE,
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
    size,
)

MAX_DEPTH = 60
MAX_NODES = 2000
MAX_MATRIX_DIM = 10

TRIG_INVERSE = {
    "sin": "asin", "cos": "acos", "tan": "atan", "sec": "asec", "csc": "acsc", "cot": "acot",
}  # fmt: skip
FUNC_ALIASES = {
    "arcsin": "asin", "arccos": "acos", "arctan": "atan",
    "arcsec": "asec", "arccsc": "acsc", "arccot": "acot",
}  # fmt: skip
OPNAME_ALIASES = {"eig": "eigenvalues"}
MATRIX_ENVS = {"matrix", "bmatrix", "pmatrix", "Bmatrix", "vmatrix", "smallmatrix"}

IMPLICIT_STARTERS = frozenset({"num", "ident", "func", "const", "begin"})
IMPLICIT_CMDS = frozenset({"frac", "sqrt", "int", "lim"})


def parse(src: str) -> Expr:
    """Parse one problem. Raises ParseError, and nothing else, on bad input."""
    if not src.strip():
        raise ParseError("empty input", 0, 0)
    tree = _Parser(tokenize(src)).problem()
    if size(tree) > MAX_NODES:
        raise ParseError(f"problem is too large (over {MAX_NODES} parts)", 0, len(src))
    return tree


def neg(e: Expr) -> Expr:
    if isinstance(e, Num):
        return Num(-e.value)
    return Mul((NEG_ONE, e))


def product(factors: list[Expr]) -> Expr:
    return factors[0] if len(factors) == 1 else Mul(tuple(factors))


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.toks = tokens
        self.i = 0
        self.depth = 0
        self.abs_depth = 0
        # Inside an integral body, "d x" ends the body. Groups inside the body reset this.
        self.diff_stop = [False]

    # -- token helpers ---------------------------------------------------------

    @property
    def tok(self) -> Token:
        return self.toks[self.i]

    def peek(self, k: int = 1) -> Token:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def advance(self) -> Token:
        t = self.toks[self.i]
        if t.kind != "eof":
            self.i += 1
        return t

    def fail(self, message: str, tok: Token | None = None) -> ParseError:
        t = tok or self.tok
        if t.kind == "eof":
            return ParseError(f"{message}, but the input ended", t.start, 0)
        return ParseError(message, t.start, max(t.end - t.start, 1))

    def expect_op(self, text: str, what: str | None = None) -> Token:
        if not self.tok.is_op(text):
            found = "the end" if self.tok.kind == "eof" else repr(self.tok.text)
            raise self.fail(f"expected {what or repr(text)}, found {found}")
        return self.advance()

    @contextmanager
    def nested(self) -> Iterator[None]:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.fail("too deeply nested")
        try:
            yield
        finally:
            self.depth -= 1

    @contextmanager
    def group_scope(self, stop_at_differential: bool = False) -> Iterator[None]:
        self.diff_stop.append(stop_at_differential)
        saved_abs, self.abs_depth = self.abs_depth, 0
        try:
            yield
        finally:
            self.diff_stop.pop()
            self.abs_depth = saved_abs

    def at_differential(self) -> bool:
        return (
            self.diff_stop[-1]
            and self.tok.kind == "ident"
            and self.tok.text == "d"
            and self.peek().kind == "ident"
        )

    # -- grammar ---------------------------------------------------------------

    def problem(self) -> Expr:
        if self.tok.kind == "opname":
            tree = self.matrix_op()
        else:
            items = [self.equation()]
            while self.tok.is_op(",", "\\\\"):
                self.advance()
                items.append(self.equation())
            if len(items) == 1:
                tree = items[0]
            else:
                eqs = []
                for item in items:
                    if not isinstance(item, Eq):
                        raise ParseError("every part of a list of equations needs an '='", 0, 0)
                    eqs.append(item)
                tree = System(tuple(eqs))
        if self.tok.kind != "eof":
            raise self.fail(f"unexpected {self.tok.text!r}")
        return tree

    def matrix_op(self) -> Expr:
        t = self.advance()
        op = OPNAME_ALIASES.get(t.text, t.text)
        arg = self.power()
        if not is_matrix_valued(arg):
            raise self.fail(f"{op} needs a matrix", t)
        return MatrixOp(op, arg)

    def equation(self) -> Expr:
        lhs = self.expr()
        if self.tok.is_op("="):
            self.advance()
            rhs = self.expr()
            if self.tok.is_op("="):
                raise self.fail("only one '=' per equation")
            return Eq(lhs, rhs)
        return lhs

    def expr(self) -> Expr:
        with self.nested():
            terms = [self.term()]
            while self.tok.is_op("+", "-"):
                sign = self.advance().text
                t = self.term()
                terms.append(neg(t) if sign == "-" else t)
            return terms[0] if len(terms) == 1 else Add(tuple(terms))

    def term(self) -> Expr:
        factors = [self.unary()]
        while True:
            if self.tok.is_op("*"):
                self.advance()
                factors.append(self.unary())
            elif self.tok.is_op("/"):
                self.advance()
                factors.append(Pow(self.unary(), NEG_ONE))
            elif self.starts_implicit_factor():
                factors.append(self.power())
            else:
                return product(factors)

    def starts_implicit_factor(self) -> bool:
        t = self.tok
        if self.at_differential():
            return False
        if t.kind in IMPLICIT_STARTERS:
            return True
        if t.kind == "cmd":
            return t.text in IMPLICIT_CMDS
        if t.is_op("(", "["):
            return True
        # A '|' opens a new absolute value only when we're not inside one waiting for it.
        return t.is_op("|") and self.abs_depth == 0

    def unary(self) -> Expr:
        if self.tok.is_op("-"):
            self.advance()
            with self.nested():
                return neg(self.unary())
        if self.tok.is_op("+"):
            self.advance()
            with self.nested():
                return self.unary()
        return self.power()

    def power(self) -> Expr:
        with self.nested():
            base = self.postfix()
            exps: list[Expr | str] = []
            caret = self.tok
            while self.tok.is_op("^"):
                if self.depth + len(exps) >= MAX_DEPTH:
                    raise self.fail("too deeply nested")
                self.advance()
                exps.append(self.exponent())
            if not exps:
                return base
            first_caret = caret
            # Right-associative: a^b^c = a^(b^c). "T" on a matrix means transpose.
            result: Expr | str = exps[-1]
            for e in reversed(exps[:-1]):
                if isinstance(result, str):
                    raise self.fail("transpose can only apply to a matrix")
                result = Pow(self.as_expr(e), result)
            if result == "T" or (isinstance(result, Sym) and result.name == "T"):
                if is_matrix_valued(base):
                    return Func("transpose", (base,))
                if result == "T":
                    raise self.fail("transpose can only apply to a matrix")
            assert not isinstance(result, str)
            if is_matrix_valued(base) and not (
                isinstance(result, Num) and result.value.denominator == 1
            ):
                raise self.fail(
                    "a matrix can only be raised to a whole-number power or T", first_caret
                )
            return Pow(base, result)

    def as_expr(self, e: Expr | str) -> Expr:
        if isinstance(e, str):
            raise self.fail("transpose can only apply to a matrix")
        return e

    def exponent(self) -> Expr | str:
        """The thing after '^': a braced group, or one token (a whole number counts as one)."""
        t = self.tok
        if t.kind == "cmd" and t.text == "top":
            self.advance()
            return "T"
        if t.is_op("(", "{") and self.peek().kind == "cmd" and self.peek().text == "top":
            close = ")" if self.advance().text == "(" else "}"
            self.advance()
            self.expect_op(close)
            return "T"
        if t.is_op("-", "+"):
            self.advance()
            inner = self.exponent()
            if isinstance(inner, str):
                raise self.fail("unexpected transpose")
            return neg(inner) if t.text == "-" else inner
        return self.postfix()

    def postfix(self) -> Expr:
        e = self.primary()
        while self.tok.is_op("!"):
            self.advance()
            e = Func("factorial", (e,))
        if self.tok.is_op("'"):
            raise self.fail("prime notation like f'(x) isn't supported; use d/dx")
        return e

    def primary(self) -> Expr:
        with self.nested():
            t = self.tok
            match t.kind:
                case "num":
                    self.advance()
                    return Num(Fraction(t.text))
                case "const":
                    self.advance()
                    return Const(t.text)
                case "ident":
                    return self.variable_or_d_dx()
                case "func":
                    return self.function()
                case "begin":
                    return self.matrix()
                case "cmd":
                    if t.text == "frac":
                        return self.frac()
                    if t.text == "sqrt":
                        return self.sqrt()
                    if t.text == "int":
                        return self.integral()
                    if t.text == "lim":
                        return self.limit()
                case "opname":
                    raise self.fail(f"{t.text} has to be the whole problem, e.g. rref(A)")
                case "op":
                    if t.text in ("(", "["):
                        return self.paren_group()
                    if t.text == "{":
                        return self.brace_group()
                    if t.text == "|":
                        return self.absolute()
            if t.kind == "eof":
                raise self.fail("expected a number, variable or '('")
            raise self.fail(f"unexpected {t.text!r}")

    # -- primaries ---------------------------------------------------------------

    def variable_or_d_dx(self) -> Expr:
        t = self.advance()
        # Plain-text derivative operator: d/dx (...)
        if (
            t.text == "d"
            and self.tok.is_op("/")
            and self.peek().kind == "ident"
            and self.peek().text == "d"
            and self.peek(2).kind == "ident"
        ):
            self.advance()
            self.advance()
            var = self.variable_name(self.advance())
            order = 1
            return Derivative(self.rest_of_group(), var, order)
        name = self.variable_name(t)
        if name == "e":
            return Const("e")
        return Sym(name)

    def variable_name(self, t: Token) -> str:
        name = t.text
        if self.tok.is_op("_"):
            self.advance()
            sub = self.advance()
            if sub.is_op("{"):
                parts = []
                while not self.tok.is_op("}"):
                    p = self.advance()
                    if p.kind not in ("num", "ident"):
                        raise self.fail("a subscript can only hold letters and digits", p)
                    parts.append(p.text)
                self.advance()
                if not parts:
                    raise self.fail("empty subscript", sub)
                name += "_" + "".join(parts)
            elif sub.kind in ("num", "ident"):
                name += "_" + sub.text
            else:
                raise self.fail("expected a subscript", sub)
        return name

    def rest_of_group(self) -> Expr:
        """Body of an operator with no closing token: everything to the end of the group."""
        return self.expr()

    def paren_group(self) -> Expr:
        close = ")" if self.advance().text == "(" else "]"
        with self.group_scope():
            e = self.expr()
        self.expect_op(close)
        return e

    def brace_group(self) -> Expr:
        self.expect_op("{")
        with self.group_scope():
            e = self.expr()
        self.expect_op("}")
        return e

    def latex_arg(self) -> Expr:
        """An argument of \\frac or \\sqrt: ``{...}``, or a single token (``\\frac12``)."""
        t = self.tok
        if t.is_op("{"):
            return self.brace_group()
        if t.kind == "num" and len(t.text) > 1 and "." not in t.text:
            # LaTeX reads \frac12 as \frac{1}{2}: take one digit, leave the rest.
            self.toks[self.i] = Token("num", t.text[1:], t.start + 1, t.end)
            return Num(Fraction(t.text[0]))
        return self.primary()

    def absolute(self) -> Expr:
        self.expect_op("|")
        with self.group_scope():
            self.abs_depth = 1  # a '|' now closes this group instead of opening a new one
            e = self.expr()
            self.expect_op("|", "a closing '|'")
        return Func("abs", (e,))

    def frac(self) -> Expr:
        self.advance()
        d_dx = self.try_leibniz()
        if d_dx is not None:
            return d_dx
        num_ = self.latex_arg()
        den = self.latex_arg()
        if num_ == ONE:
            return Pow(den, NEG_ONE)
        return Mul((num_, Pow(den, NEG_ONE)))

    def try_leibniz(self) -> Expr | None:
        """``\\frac{d}{dx} f`` or ``\\frac{d^2}{dx^2} f``. Returns None if it isn't one."""
        j = self.i
        last = len(self.toks) - 1
        toks = [self.toks[min(k, last)] for k in range(j, j + 20)]
        j = 0

        def op(k: int, text: str) -> bool:
            return toks[k].kind == "op" and toks[k].text == text

        def d(k: int) -> bool:
            return toks[k].kind == "ident" and toks[k].text == "d"

        if not (op(j, "{") and d(j + 1)):
            return None

        def order_at(k: int) -> tuple[int, int] | None:
            """``^2`` or ``^{2}`` starting at k: (order, index after it)."""
            if toks[k + 1].kind == "num" and toks[k + 1].text.isdigit():
                return int(toks[k + 1].text), k + 2
            if op(k + 1, "{") and toks[k + 2].kind == "num" and op(k + 3, "}"):
                return int(toks[k + 2].text), k + 4
            return None

        k = j + 2
        order = 1
        if op(k, "^"):
            found = order_at(k)
            if found is None:
                return None
            order, k = found
        if not (op(k, "}") and op(k + 1, "{") and d(k + 2) and toks[k + 3].kind == "ident"):
            return None
        var_tok = toks[k + 3]
        k += 4
        if op(k, "^"):
            found = order_at(k)
            if found is None or found[0] != order:
                raise self.fail("the orders on top and bottom of d/dx don't match", toks[k])
            k = found[1]
        if not op(k, "}"):
            return None
        if not 1 <= order <= 10:
            raise self.fail("derivative order must be between 1 and 10", toks[j])
        self.i += k + 1
        return Derivative(self.rest_of_group(), var_tok.text, order)

    def sqrt(self) -> Expr:
        self.advance()
        index: Expr = Num(Fraction(2))
        if self.tok.is_op("["):
            self.advance()
            with self.group_scope():
                index = self.expr()
            self.expect_op("]")
        # plain-text sqrt(x), or LaTeX \sqrt{x}
        radicand = self.paren_group() if self.tok.is_op("(") else self.latex_arg()
        if isinstance(index, Num):
            return Pow(radicand, Num(1 / index.value)) if index.value else self.zero_root()
        return Pow(radicand, Pow(index, NEG_ONE))

    def zero_root(self) -> Expr:
        raise self.fail("a 0th root isn't defined")

    def function(self) -> Expr:
        t = self.advance()
        name = FUNC_ALIASES.get(t.text, t.text)
        base: Expr | None = None
        if self.tok.is_op("_"):
            if name != "log":
                raise self.fail(f"\\{t.text} can't take a subscript")
            self.advance()
            base = self.latex_arg()
        power: Expr | None = None
        if self.tok.is_op("^"):
            self.advance()
            p = self.exponent()
            if isinstance(p, str):
                raise self.fail("transpose can only apply to a matrix")
            if p == NEG_ONE and name in TRIG_INVERSE:
                name = TRIG_INVERSE[name]
            else:
                power = p
        arg = self.function_arg(t)
        result = self.apply(name, arg, base)
        return Pow(result, power) if power is not None else result

    def function_arg(self, fn: Token) -> Expr:
        if self.tok.is_op("("):
            return self.paren_group()
        if self.tok.is_op("{"):
            return self.brace_group()
        if self.tok.kind == "eof" or (self.tok.kind == "op" and not self.tok.is_op("-", "|", "[")):
            raise self.fail(f"{fn.text} needs an argument")
        # \sin 2x -> sin(2x): take simple factors, stop at the next function or operator.
        if self.tok.is_op("-"):
            self.advance()
            return neg(self.function_arg(fn))
        factors = [self.power()]
        while self.tok.kind in ("num", "ident", "const") and not self.at_differential():
            factors.append(self.power())
        return product(factors)

    def apply(self, name: str, arg: Expr, base: Expr | None) -> Expr:
        match name:
            case "ln":
                return Func("log", (arg,))
            case "log":
                return Func("log", (arg, base if base is not None else Num(Fraction(10))))
            case "exp":
                return Pow(Const("e"), arg)
            case "det":
                return Func("det", (arg,))
        return Func(name, (arg,))

    def integral(self) -> Expr:
        start = self.advance()
        lower: Expr | None = None
        upper: Expr | None = None
        for _ in range(2):
            if self.tok.is_op("_") and lower is None:
                self.advance()
                lower = self.bound()
            elif self.tok.is_op("^") and upper is None:
                self.advance()
                upper = self.bound()
        if (lower is None) != (upper is None):
            raise self.fail("a definite integral needs both bounds", start)
        with self.group_scope(stop_at_differential=True):
            body = ONE if self.at_differential() else self.expr()
            if not self.at_differential():
                raise self.fail("expected dx (or d plus the variable) to end the integral")
        self.advance()  # the "d"
        var = self.variable_name(self.advance())
        return Integral(body, var, lower, upper)

    def bound(self) -> Expr:
        if self.tok.is_op("{"):
            return self.brace_group()
        if self.tok.is_op("-"):
            self.advance()
            return neg(self.bound())
        return self.primary()

    def limit(self) -> Expr:
        start = self.advance()
        if self.tok.is_op("_"):
            self.advance()
        close = ""
        if self.tok.is_op("{", "("):
            close = "}" if self.advance().text == "{" else ")"
        var_tok = self.tok
        if var_tok.kind != "ident":
            raise self.fail("expected the limit variable, as in x \\to 0", var_tok)
        self.advance()
        var = self.variable_name(var_tok)
        if not (self.tok.kind == "cmd" and self.tok.text == "to"):
            raise self.fail("expected \\to")
        self.advance()
        side = self.strip_side_marker(close)
        with self.group_scope():
            point = self.expr() if close else self.unary()
        if close:
            self.expect_op(close)
        if self.tok.kind == "eof":
            raise self.fail("the limit has nothing to take the limit of", start)
        return Limit(self.rest_of_group(), var, point, side)

    def strip_side_marker(self, close: str) -> str:
        """Find a one-sided marker (``0^+``, ``0^{-}``, ``0+``) before the closing token.

        The marker is removed from the token stream, and "+", "-" or "" is returned.
        """
        j = self.i
        depth = 0
        while j < len(self.toks) and self.toks[j].kind != "eof":
            t = self.toks[j]
            if t.kind == "op" and t.text in "({[":
                depth += 1
            elif t.kind == "op" and t.text in ")}]":
                if depth == 0:
                    break
                depth -= 1
            j += 1
        if not close:
            return ""
        end = j  # index of the closing token
        tail = [t.text if t.kind == "op" else None for t in self.toks[max(self.i, end - 4) : end]]
        for pattern in (["^", "{", "+", "}"], ["^", "{", "-", "}"], ["^", "+"], ["^", "-"]):
            n = len(pattern)
            if tail[-n:] == pattern:
                side = "+" if "+" in pattern else "-"
                del self.toks[end - n : end]
                return side
        if len(tail) >= 2 and tail[-1] in ("+", "-") and end - 1 > self.i:
            side = tail[-1]
            assert side is not None
            del self.toks[end - 1 : end]
            return side
        return ""

    def matrix(self) -> Expr:
        begin = self.advance()
        env = begin.text
        if env not in MATRIX_ENVS:
            raise self.fail(f"unsupported environment {env!r}", begin)
        rows: list[tuple[Expr, ...]] = []
        row: list[Expr] = []
        with self.group_scope():
            while True:
                if self.tok.kind == "end":
                    break
                row.append(self.expr())
                if self.tok.is_op("&"):
                    self.advance()
                    continue
                if self.tok.is_op("\\\\"):
                    self.advance()
                    rows.append(tuple(row))
                    row = []
                    continue
                if self.tok.kind != "end":
                    raise self.fail("expected '&', '\\\\' or \\end")
        end = self.advance()
        if end.text != env:
            raise self.fail(f"\\begin{{{env}}} is closed by \\end{{{end.text}}}", end)
        if row:
            rows.append(tuple(row))
        if not rows:
            raise self.fail("empty matrix", begin)
        widths = {len(r) for r in rows}
        if len(widths) != 1:
            raise self.fail("every row of a matrix needs the same number of entries", begin)
        if len(rows) > MAX_MATRIX_DIM or len(rows[0]) > MAX_MATRIX_DIM:
            raise self.fail(f"matrices are limited to {MAX_MATRIX_DIM}x{MAX_MATRIX_DIM}", begin)
        m = Matrix(tuple(rows))
        return Func("det", (m,)) if env == "vmatrix" else m

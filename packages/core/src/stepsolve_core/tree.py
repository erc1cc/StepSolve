"""The expression tree every input becomes.

Nodes are immutable and hashable. The parser builds only these node types:
subtraction is already ``Add(a, Mul(-1, b))`` and division ``Mul(a, Pow(b, -1))``,
so the canonicalizer has fewer shapes to deal with.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

# Function names the tree uses. The parser maps every spelling (\arcsin, sin^{-1}, asin) to these.
FUNCTIONS = frozenset(
    {
        "sin", "cos", "tan", "sec", "csc", "cot",
        "asin", "acos", "atan", "asec", "acsc", "acot",
        "sinh", "cosh", "tanh",
        "log",  # log(x) is natural log; log(x, b) is log base b
        "abs", "factorial",
        "det", "transpose",
    }
)  # fmt: skip

# Tasks on a whole matrix that are not expressions themselves; only allowed at the top level.
# (det, inverse and transpose are expressions: Func("det"), Pow(M, -1), Func("transpose").)
MATRIX_OPS = frozenset({"rref", "rank", "eigenvalues", "eigenvectors", "nullspace"})

CONSTANTS = frozenset({"e", "pi", "oo"})  # oo is infinity, as in SymPy


@dataclass(frozen=True, slots=True)
class Num:
    value: Fraction


@dataclass(frozen=True, slots=True)
class Sym:
    name: str


@dataclass(frozen=True, slots=True)
class Const:
    name: str  # one of CONSTANTS


@dataclass(frozen=True, slots=True)
class Add:
    args: tuple[Expr, ...]


@dataclass(frozen=True, slots=True)
class Mul:
    args: tuple[Expr, ...]


@dataclass(frozen=True, slots=True)
class Pow:
    base: Expr
    exp: Expr


@dataclass(frozen=True, slots=True)
class Func:
    name: str  # one of FUNCTIONS
    args: tuple[Expr, ...]


@dataclass(frozen=True, slots=True)
class Matrix:
    rows: tuple[tuple[Expr, ...], ...]

    @property
    def shape(self) -> tuple[int, int]:
        return len(self.rows), len(self.rows[0])


@dataclass(frozen=True, slots=True)
class Integral:
    body: Expr
    var: str
    lower: Expr | None = None
    upper: Expr | None = None


@dataclass(frozen=True, slots=True)
class Derivative:
    body: Expr
    var: str
    order: int = 1


@dataclass(frozen=True, slots=True)
class Limit:
    body: Expr
    var: str
    point: Expr
    side: str = ""  # "", "+" or "-"


@dataclass(frozen=True, slots=True)
class Eq:
    lhs: Expr
    rhs: Expr


@dataclass(frozen=True, slots=True)
class System:
    """Several equations to solve together, e.g. ``x + y = 3, x - y = 1``."""

    eqs: tuple[Eq, ...]


@dataclass(frozen=True, slots=True)
class MatrixOp:
    """A top-level matrix task such as ``rref`` of a matrix."""

    op: str  # one of MATRIX_OPS
    arg: Expr


Expr = (
    Num | Sym | Const | Add | Mul | Pow | Func | Matrix | Integral | Derivative | Limit | Eq
    | System | MatrixOp
)  # fmt: skip

BINDERS = (Integral, Derivative, Limit)


def num(value: int | str | Fraction) -> Num:
    return Num(Fraction(value))


ZERO = num(0)
ONE = num(1)
NEG_ONE = num(-1)


def children(e: Expr) -> tuple[Expr, ...]:
    """Every direct sub-expression, in a fixed order."""
    match e:
        case Num() | Sym() | Const():
            return ()
        case Add(args) | Mul(args) | Func(_, args):
            return args
        case Pow(b, x):
            return (b, x)
        case Matrix(rows):
            return tuple(x for row in rows for x in row)
        case Integral(body, _, lo, hi):
            return (body,) + tuple(x for x in (lo, hi) if x is not None)
        case Derivative(body, _, _):
            return (body,)
        case Limit(body, _, point, _):
            return (body, point)
        case Eq(lhs, rhs):
            return (lhs, rhs)
        case System(eqs):
            return eqs
        case MatrixOp(_, arg):
            return (arg,)
    raise TypeError(f"not an expression: {e!r}")


def size(e: Expr) -> int:
    """Number of nodes. Iterative, so a very deep tree can't overflow the stack."""
    count, stack = 0, [e]
    while stack:
        node = stack.pop()
        count += 1
        stack.extend(children(node))
    return count


def is_matrix_valued(e: Expr) -> bool:
    """True when ``e`` evaluates to a matrix (matrix literal, product with one, inverse, ...)."""
    match e:
        case Matrix():
            return True
        case Add(args) | Mul(args):
            return any(is_matrix_valued(a) for a in args)
        case Pow(b, _):
            return is_matrix_valued(b)
        case Func("transpose", (a,)):
            return is_matrix_valued(a)
    return False

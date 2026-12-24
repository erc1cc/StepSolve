"""What a solution is made of: problems, methods, steps, and the states between steps.

A method is a chain of **states**. The first state is the problem itself and each step
says how the next state follows from the one before (its ``relation``). The verifier
(``verify.py``) checks every link of the chain with SymPy, plus the final answer against
SymPy's own answer, so a method that is wrong anywhere never reaches the student.

States are SymPy objects (expressions, ``Eq``, matrices) or one of the small wrappers
below for things SymPy has no object for: "x = 2 or x = 3", an augmented matrix, a
solved system, an antiderivative evaluated between bounds (``Evaluated``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import sympy as sp

# How a step's state follows from the previous one. Each is checked differently:
#   equal      same value (same function, same number, same solution set)
#   inner      a limit whose inside was rewritten: the insides are the same function too
#   implies    every solution of the previous state solves this one (squaring, clearing
#              denominators); a later "filter" step must throw out the extras
#   filter     keeps exactly the candidates that solve the original problem
#   row_equiv  matrices related by row operations (same reduced row echelon form)
#   setup      restates the task in a new form (e.g. eigenvalues -> det(A - λI) = 0); only
#              the final answer check vouches for it, so methods keep these to the start
#   note       no new state, only a remark such as "let u = x^2"; its claims are checked
Relation = Literal["equal", "inner", "implies", "filter", "row_equiv", "setup", "note"]


@dataclass(frozen=True)
class Step:
    rule: str  # short name of what was done, e.g. "Power rule"
    why: str  # one sentence, shown under the step
    state: Any = None  # the new state (ignored for notes)
    relation: Relation = "equal"
    note: str | None = None  # extra LaTeX shown with the step, e.g. "u = x^2"
    claims: tuple[tuple[Any, Any], ...] = ()  # (a, b) pairs that must be equal


@dataclass
class Method:
    id: str  # stable identifier, e.g. "u_substitution"
    name: str  # shown on the card
    when: str  # "when to use it", shown on the card
    start: Any  # the problem as the method's first state
    steps: list[Step]
    answer: Any  # the method's final answer (normally the last state)
    # u = g(x) substitutions made along the way, so states written in u can be
    # compared with states written in x: {u: g(x)}.
    subs: dict[Any, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Problem:
    kind: str  # from canonical.classify
    obj: Any  # the SymPy object for the whole problem
    var: Any  # the main variable (a Symbol) or None
    symbols: tuple[Any, ...]  # every Symbol in the problem


# -- state wrappers ------------------------------------------------------------------


@dataclass(frozen=True)
class Disj:
    """Several equations, any of which may hold: ``x - 2 = 0  or  x - 3 = 0``."""

    eqs: tuple[Any, ...]


@dataclass(frozen=True)
class SolSet:
    """The final set of real solutions of an equation in ``var`` (may be empty)."""

    var: Any
    values: tuple[Any, ...]


@dataclass(frozen=True)
class Sys:
    """Equations that must all hold together."""

    eqs: tuple[Any, ...]


@dataclass(frozen=True)
class SysSol:
    """A solved system: one value per variable, or a parametric family, or none."""

    values: tuple[tuple[Any, Any], ...]  # ((x, 1), (y, 2)); empty with none=True
    none: bool = False


@dataclass(frozen=True)
class Aug:
    """An augmented matrix ``[A | B]``: ``split`` is the number of columns of A."""

    matrix: Any
    split: int


class Evaluated(sp.Expr):  # type: ignore[misc]
    """``[F(x)]_{x=a}^{b}``, i.e. ``F(b) - F(a)``: a SymPy expression, so it can sit in sums."""

    is_commutative = True

    def __new__(cls, f: Any, var: Any, lower: Any, upper: Any) -> Evaluated:
        obj: Evaluated = sp.Expr.__new__(cls, *(as_sympy(a) for a in (f, var, lower, upper)))
        return obj

    @property
    def free_symbols(self) -> set[Any]:
        f, var, lower, upper = self.args
        out: set[Any] = (f.free_symbols - {var}) | lower.free_symbols | upper.free_symbols
        return out

    def doit(self, **hints: Any) -> Any:
        f, var, lower, upper = self.args
        if hints.get("deep", True):
            f = f.doit(**hints)
        return f.subs(var, upper) - f.subs(var, lower)

    def _eval_evalf(self, prec: int) -> Any:
        return self.doit()._eval_evalf(prec)

    def _latex(self, printer: Any) -> str:
        f, var, lower, upper = (printer._print(a) for a in self.args)
        return rf"\Big[ {f} \Big]_{{{var} = {lower}}}^{{{upper}}}"


class Frac(sp.Expr):  # type: ignore[misc]
    """``n/d`` shown as one fraction exactly as built: SymPy would cancel or reshape it."""

    is_commutative = True

    def __new__(cls, n: Any, d: Any) -> Frac:
        obj: Frac = sp.Expr.__new__(cls, as_sympy(n), as_sympy(d))
        return obj

    def doit(self, **hints: Any) -> Any:
        n, d = self.args
        if hints.get("deep", True):
            n, d = n.doit(**hints), d.doit(**hints)
        return n / d

    def _eval_evalf(self, prec: int) -> Any:
        return self.doit()._eval_evalf(prec)

    def _latex(self, printer: Any) -> str:
        n, d = (printer._print(a) for a in self.args)
        return rf"\frac{{{n}}}{{{d}}}"


@dataclass(frozen=True)
class Text:
    """A state that is only words, e.g. "no real solutions" (always paired with a value)."""

    latex: str
    value: Any


def as_sympy(v: Any) -> Any:
    """Python numbers -> SymPy numbers. Never strings: nothing here parses text."""
    if isinstance(v, bool):
        raise TypeError("bool is not a number")
    if isinstance(v, int):
        return sp.Integer(v)
    return v


def unwrap(e: Any) -> Any:
    """Replace display-only nodes (``Frac``, ``Evaluated``) with plain SymPy."""
    if isinstance(e, sp.Basic) and e.has(Frac, Evaluated):
        return e.replace(lambda n: isinstance(n, (Frac, Evaluated)), lambda n: n.doit(deep=False))
    return e


def value(state: Any) -> Any:
    """The SymPy value of a state, with every unevaluated operation carried out."""
    state = unwrap(state)
    if isinstance(state, Text):
        return value(state.value)
    if isinstance(state, sp.MatrixBase):
        return state.applyfunc(lambda e: e.doit())
    if isinstance(state, sp.Basic):
        return state.doit()
    return state


@dataclass(frozen=True)
class Span:
    """A subspace given by a basis (bases aren't unique, so these compare by span)."""

    vectors: tuple[Any, ...]


@dataclass(frozen=True)
class EigenPairs:
    """Each eigenvalue with a basis of its eigenspace."""

    pairs: tuple[tuple[Any, Span], ...]

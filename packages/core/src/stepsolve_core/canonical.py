"""Canonical form: one tree (and one hash) for every way of writing the same problem.

"The same problem" means the same up to:

- order of terms in a sum and of scalar factors in a product (matrix factors keep their order)
- grouping: ``(a + b) + c`` vs ``a + (b + c)``
- exact constant folding: ``2·3 → 6``, ``4^{1/2} → 2``, ``x·x → x^2``, ``x + x → 2x``
- a number times a single sum: ``2(x + 1) → 2x + 2``, ``-(x - 1) → -x + 1``
- which letters are used: ``∫ 2t dt`` and ``∫ 2x dx`` are the same problem
- sides of an equation: ``x^2 = 4``, ``4 = x^2`` and ``x^2 - 4 = 0`` are the same

It is deliberately **not** full algebraic equivalence: ``x^2 - 1`` and ``(x - 1)(x + 1)``
stay different. Deciding that needs simplification, which is slow and unbounded, and two
problems that are merely equal can need different methods anyway.

Variable naming:

- Variables bound by a **definite** integral or a limit are renamed by nesting level
  (``_b0``, ``_b1``…, like de Bruijn levels), so sibling scopes never interact.
- Every other variable is free, including the ``x`` of ``d/dx`` and of an indefinite
  integral, since the answer is still written in it. Free variables are relabelled
  ``v0, v1, …`` by a canonical labelling (below), and ``Canonical.names`` maps them back
  to the student's letters.

Canonical labelling of free variables: each variable gets an invariant signature (the
normalized tree with that variable marked and all others blanked). Variables are ordered
by signature, and only variables with equal signatures are tried in every order, keeping
the lexicographically smallest serialization. That's exact when the tied groups allow at
most ``MAX_LABELINGS`` orders, which covers every realistic homework problem.
"""

from __future__ import annotations

import hashlib
import itertools
import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction

from stepsolve_core.tree import (
    NEG_ONE,
    ONE,
    ZERO,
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
    children,
    is_matrix_valued,
)

CANON_VERSION = "2"
MAX_LABELINGS = 720
MAX_FOLD_EXPONENT = 1000
MAX_FOLD_BITS = 4096
MAX_FOLD_FACTORIAL = 20
BOUND_PREFIX = "_b"


@dataclass(frozen=True, slots=True)
class Canonical:
    kind: str
    tree: Expr
    key: str  # the serialization; equal keys mean the same problem
    hash: str  # sha256 of version + key, used as the cache key
    names: dict[str, str]  # canonical free-variable name -> the student's name


def canonicalize(e: Expr) -> Canonical:
    kind = classify(e)
    bound = rename_bound(e, {}, 0)
    tree, names = label_free_variables(normalize(bound))
    key = serialize(tree)
    digest = hashlib.sha256(f"stepsolve-canon-v{CANON_VERSION}|{key}".encode()).hexdigest()
    return Canonical(kind, tree, key, digest, names)


# -- problem kind -----------------------------------------------------------------------


def classify(e: Expr) -> str:
    match e:
        case Integral(Integral(_, _, inner_lo, _), _, lo, _) if (
            lo is not None and inner_lo is not None
        ):
            return "double_integral"
        case Integral(_, _, lo, _):
            return "indefinite_integral" if lo is None else "definite_integral"
        case Derivative():
            return "derivative"
        case Limit():
            return "limit"
        case Eq(lhs, rhs):
            return "linear_system" if is_matrix_valued(lhs) or is_matrix_valued(rhs) else "equation"
        case System():
            return "system"
        case MatrixOp(op, _):
            return op
        case Func("det", _):
            return "determinant"
        case Func("transpose", _):
            return "transpose"
        case Pow(b, Num(v)) if v == -1 and is_matrix_valued(b):
            return "inverse"
    return "matrix_expression" if is_matrix_valued(e) else "expression"


# -- serialization ----------------------------------------------------------------------


def serialize(e: Expr) -> str:
    match e:
        case Num(v):
            return str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"
        case Sym(name):
            return name
        case Const(name):
            return f"#{name}"
        case Add(args):
            return "(+ " + " ".join(serialize(a) for a in args) + ")"
        case Mul(args):
            return "(* " + " ".join(serialize(a) for a in args) + ")"
        case Pow(b, x):
            return f"(^ {serialize(b)} {serialize(x)})"
        case Func(name, args):
            return f"({name} " + " ".join(serialize(a) for a in args) + ")"
        case Matrix(rows):
            body = " ".join("(" + " ".join(serialize(x) for x in r) + ")" for r in rows)
            return f"(mat {body})"
        case Integral(body, var, lo, hi):
            bounds = "" if lo is None or hi is None else f" {serialize(lo)} {serialize(hi)}"
            return f"(int {serialize(body)} {var}{bounds})"
        case Derivative(body, var, order):
            return f"(diff {serialize(body)} {var} {order})"
        case Limit(body, var, point, side):
            return f"(lim {serialize(body)} {var} {serialize(point)}{' ' + side if side else ''})"
        case Eq(lhs, rhs):
            return f"(= {serialize(lhs)} {serialize(rhs)})"
        case System(eqs):
            return "(sys " + " ".join(serialize(q) for q in eqs) + ")"
        case MatrixOp(op, arg):
            return f"(op {op} {serialize(arg)})"
    raise TypeError(f"not an expression: {e!r}")


def sort_key(e: Expr) -> tuple[int, str]:
    # Numbers first, then everything else by serialization. Any fixed order would do.
    return (0 if isinstance(e, Num) else 1, serialize(e))


# -- renaming ---------------------------------------------------------------------------


def rename(e: Expr, f: Callable[[str], str]) -> Expr:
    """Apply ``f`` to every variable name, including binder variables."""
    match e:
        case Num() | Const():
            return e
        case Sym(name):
            return Sym(f(name))
        case Add(args):
            return Add(tuple(rename(a, f) for a in args))
        case Mul(args):
            return Mul(tuple(rename(a, f) for a in args))
        case Pow(b, x):
            return Pow(rename(b, f), rename(x, f))
        case Func(name, args):
            return Func(name, tuple(rename(a, f) for a in args))
        case Matrix(rows):
            return Matrix(tuple(tuple(rename(x, f) for x in r) for r in rows))
        case Integral(body, var, lo, hi):
            return Integral(
                rename(body, f),
                f(var),
                None if lo is None else rename(lo, f),
                None if hi is None else rename(hi, f),
            )
        case Derivative(body, var, order):
            return Derivative(rename(body, f), f(var), order)
        case Limit(body, var, point, side):
            return Limit(rename(body, f), f(var), rename(point, f), side)
        case Eq(lhs, rhs):
            return Eq(rename(lhs, f), rename(rhs, f))
        case System(eqs):
            return System(tuple(Eq(rename(q.lhs, f), rename(q.rhs, f)) for q in eqs))
        case MatrixOp(op, arg):
            return MatrixOp(op, rename(arg, f))
    raise TypeError(f"not an expression: {e!r}")


def rename_bound(e: Expr, env: dict[str, str], level: int) -> Expr:
    """Give variables bound by definite integrals and limits a name from their nesting level."""

    def sub(x: Expr) -> Expr:
        return rename_bound(x, env, level)

    match e:
        case Sym(name):
            return Sym(env.get(name, name))
        case Integral(body, var, lo, hi) if lo is not None and hi is not None:
            inner = {**env, var: f"{BOUND_PREFIX}{level}"}
            return Integral(rename_bound(body, inner, level + 1), inner[var], sub(lo), sub(hi))
        case Limit(body, var, point, side):
            inner = {**env, var: f"{BOUND_PREFIX}{level}"}
            return Limit(rename_bound(body, inner, level + 1), inner[var], sub(point), side)
        case Integral(body, var, lo, hi):
            return Integral(sub(body), env.get(var, var), lo, hi)
        case Derivative(body, var, order):
            return Derivative(sub(body), env.get(var, var), order)
        case Num() | Const():
            return e
        case Add(args):
            return Add(tuple(sub(a) for a in args))
        case Mul(args):
            return Mul(tuple(sub(a) for a in args))
        case Pow(b, x):
            return Pow(sub(b), sub(x))
        case Func(name, args):
            return Func(name, tuple(sub(a) for a in args))
        case Matrix(rows):
            return Matrix(tuple(tuple(sub(x) for x in r) for r in rows))
        case Eq(lhs, rhs):
            return Eq(sub(lhs), sub(rhs))
        case System(eqs):
            return System(tuple(Eq(sub(q.lhs), sub(q.rhs)) for q in eqs))
        case MatrixOp(op, arg):
            return MatrixOp(op, sub(arg))
    raise TypeError(f"not an expression: {e!r}")


def free_variables(e: Expr) -> list[str]:
    """Free variable names in first-appearance order (bound names start with ``_b``)."""
    seen: dict[str, None] = {}

    def walk(x: Expr) -> None:
        match x:
            case Sym(name):
                if not name.startswith(BOUND_PREFIX):
                    seen.setdefault(name)
            case Integral(body, var, lo, hi):
                if not var.startswith(BOUND_PREFIX):
                    seen.setdefault(var)
                for c in (body, lo, hi):
                    if c is not None:
                        walk(c)
            case Derivative(body, var, _):
                seen.setdefault(var)
                walk(body)
            case Limit(body, _, point, _):
                walk(body)
                walk(point)
            case _:
                for c in children(x):
                    walk(c)

    walk(e)
    return list(seen)


def label_free_variables(e: Expr) -> tuple[Expr, dict[str, str]]:
    names = free_variables(e)
    if not names:
        return e, {}

    def signature(v: str) -> str:
        return serialize(normalize(rename(e, lambda n: "@" if n == v else _mask(n))))

    sigs = {v: signature(v) for v in names}
    groups: list[list[str]] = []
    for v in sorted(names, key=lambda n: (sigs[n], n)):
        if groups and sigs[groups[-1][0]] == sigs[v]:
            groups[-1].append(v)
        else:
            groups.append([v])

    total = math.prod(math.factorial(len(g)) for g in groups)
    orders: Iterator[tuple[tuple[str, ...], ...]]
    if total <= MAX_LABELINGS:
        orders = itertools.product(*(itertools.permutations(g) for g in groups))
    else:  # too many ties to try them all: fall back to name order (stable, not complete)
        orders = iter([tuple(tuple(g) for g in groups)])

    best: tuple[str, Expr, dict[str, str]] | None = None
    for order in orders:
        flat = [v for g in order for v in g]
        mapping = {v: f"v{i}" for i, v in enumerate(flat)}
        tree = normalize(rename(e, _lookup(mapping)))
        key = serialize(tree)
        if best is None or key < best[0]:
            best = (key, tree, {c: v for v, c in mapping.items()})
    assert best is not None
    return best[1], best[2]


def _lookup(mapping: dict[str, str]) -> Callable[[str], str]:
    return lambda n: mapping.get(n, n)


def _mask(name: str) -> str:
    return name if name.startswith(BOUND_PREFIX) else "?"


# -- normalization ----------------------------------------------------------------------


def normalize(e: Expr) -> Expr:
    match e:
        case Num() | Sym() | Const():
            return e
        case Add(args):
            return make_add([normalize(a) for a in args])
        case Mul(args):
            return make_mul([normalize(f) for f in factors_of(args)])
        case Pow(b, x):
            return make_pow(normalize(b), normalize(x))
        case Func(name, args):
            return make_func(name, tuple(normalize(a) for a in args))
        case Matrix(rows):
            return Matrix(tuple(tuple(normalize(x) for x in r) for r in rows))
        case Integral(body, var, lo, hi):
            return Integral(
                normalize(body),
                var,
                None if lo is None else normalize(lo),
                None if hi is None else normalize(hi),
            )
        case Derivative(body, var, order):
            return Derivative(normalize(body), var, order)
        case Limit(body, var, point, side):
            return Limit(normalize(body), var, normalize(point), side)
        case Eq(lhs, rhs):
            return make_eq(lhs, rhs)
        case System(eqs):
            normed = {serialize(q): q for q in (make_eq(q.lhs, q.rhs) for q in eqs)}
            return System(tuple(normed[k] for k in sorted(normed)))
        case MatrixOp(op, arg):
            return MatrixOp(op, normalize(arg))
    raise TypeError(f"not an expression: {e!r}")


def factors_of(args: tuple[Expr, ...]) -> list[Expr]:
    """A product's factors, however they were grouped. Done before the factors themselves are
    normalized: in ``(-(1 + x))·x`` the inner product alone would distribute its sign, and
    ``-1·(1 + x)·x`` would not."""
    out: list[Expr] = []
    for a in args:
        out.extend(factors_of(a.args) if isinstance(a, Mul) else (a,))
    return out


def make_eq(lhs: Expr, rhs: Expr) -> Eq:
    """``a = b`` becomes ``a - b = 0``, with whichever sign serializes smaller."""
    if is_matrix_valued(lhs) or is_matrix_valued(rhs):
        # Matrix equations keep both sides: "A·x - b = 0" would need a zero matrix
        # of the right shape.
        return Eq(normalize(lhs), normalize(rhs))
    diff = normalize(Add((lhs, Mul((NEG_ONE, rhs)))))
    flipped = normalize(Mul((NEG_ONE, diff)))
    return Eq(min(diff, flipped, key=serialize), ZERO)


def split_coeff(term: Expr) -> tuple[Fraction, Expr | None]:
    """``3·x·y`` -> (3, x·y). A bare number is (n, None)."""
    if isinstance(term, Num):
        return term.value, None
    if isinstance(term, Mul) and isinstance(term.args[0], Num):
        rest = term.args[1:]
        return term.args[0].value, rest[0] if len(rest) == 1 else Mul(rest)
    return Fraction(1), term


def make_add(args: list[Expr]) -> Expr:
    flat: list[Expr] = []
    for a in args:
        flat.extend(a.args if isinstance(a, Add) else (a,))
    const = Fraction(0)
    coeffs: dict[Expr, Fraction] = {}
    for t in flat:
        c, rest = split_coeff(t)
        if rest is None:
            const += c
        else:
            coeffs[rest] = coeffs.get(rest, Fraction(0)) + c
    terms: list[Expr] = []
    for rest, c in coeffs.items():
        if c == 0:
            continue
        terms.append(rest if c == 1 else make_mul([Num(c), rest]))
    if const != 0:
        terms.append(Num(const))
    if not terms:
        return ZERO
    if len(terms) == 1:
        return terms[0]
    return Add(tuple(sorted(terms, key=sort_key)))


def make_mul(args: list[Expr]) -> Expr:
    flat: list[Expr] = []
    for a in args:
        flat.extend(a.args if isinstance(a, Mul) else (a,))
    coeff = Fraction(1)
    scalars: list[Expr] = []
    matrices: list[Expr] = []  # order matters: AB != BA
    for f in flat:
        if isinstance(f, Num):
            coeff *= f.value
        elif is_matrix_valued(f):
            matrices.append(f)
        else:
            scalars.append(f)
    if coeff == 0 and not matrices:
        return ZERO
    scalars = combine_powers(scalars)
    # Fold numbers that came out of combining powers (e.g. 2·2^{-1}).
    rest: list[Expr] = []
    for s in scalars:
        if isinstance(s, Num):
            coeff *= s.value
        else:
            rest.append(s)
    if coeff == 0 and not matrices:
        return ZERO
    # A number times a single sum distributes: 2(x + 1) -> 2x + 2.
    if coeff != 1 and len(rest) == 1 and not matrices and isinstance(rest[0], Add):
        return make_add([make_mul([Num(coeff), t]) for t in rest[0].args])
    factors: list[Expr] = sorted(rest, key=sort_key) + matrices
    if coeff != 1:
        factors.insert(0, Num(coeff))
    if not factors:
        return Num(coeff)
    if len(factors) == 1:
        return factors[0]
    return Mul(tuple(factors))


def combine_powers(factors: list[Expr]) -> list[Expr]:
    """``x · x^2 → x^3``. Only same-sign integer exponents combine, so domains never change
    (``x^2 · x^{-1}`` stays as it is: the first is defined at 0, ``x`` would be too)."""
    by_base: dict[Expr, list[Expr]] = {}
    for f in factors:
        base, exp = (f.base, f.exp) if isinstance(f, Pow) else (f, ONE)
        by_base.setdefault(base, []).append(exp)
    out: list[Expr] = []
    for base, exps in by_base.items():
        if len(exps) == 1:
            out.append(make_pow(base, exps[0]))
            continue
        ints = [x.value for x in exps if isinstance(x, Num) and x.value.denominator == 1]
        if len(ints) == len(exps) and (all(v > 0 for v in ints) or all(v < 0 for v in ints)):
            out.append(make_pow(base, Num(Fraction(sum(ints)))))
        else:
            out.extend(make_pow(base, x) for x in exps)
    return out


def make_pow(base: Expr, exp: Expr) -> Expr:
    matrix = is_matrix_valued(base)
    if exp == ONE:
        return base
    if exp == ZERO and not matrix:
        return ONE
    if base == ONE:
        return ONE
    if isinstance(base, Num) and isinstance(exp, Num):
        folded = fold_power(base.value, exp.value)
        if folded is not None:
            return Num(folded)
    if isinstance(exp, Num) and exp.value.denominator == 1 and not matrix:
        # (a^m)^n = a^(mn) for integer n, and (ab)^n = a^n b^n, but only when that can't
        # widen the domain: (x^{1/2})^2 is defined for x >= 0 and x everywhere. Safe when m
        # is an integer, when n = -1, or when the base is a positive constant like e.
        if isinstance(base, Pow) and _power_merge_safe(base.base, base.exp, exp):
            return make_pow(base.base, make_mul([base.exp, exp]))
        if isinstance(base, Mul):
            return make_mul([make_pow(f, exp) for f in base.args])
    return Pow(base, exp)


def _power_merge_safe(a: Expr, m: Expr, n: Num) -> bool:
    if isinstance(m, Num) and m.value.denominator == 1:
        return True
    if n.value == -1:
        return True
    return isinstance(a, Const) and a.name in ("e", "pi") or (isinstance(a, Num) and a.value > 0)


def fold_power(b: Fraction, x: Fraction) -> Fraction | None:
    """Exact ``b^x`` when it's a small rational, otherwise None (left unevaluated)."""
    if b == 0:
        return Fraction(0) if x > 0 else None
    if x.denominator == 1:
        n = abs(x.numerator)
        bits = max(b.numerator.bit_length(), b.denominator.bit_length())
        if n > MAX_FOLD_EXPONENT or n * bits > MAX_FOLD_BITS:
            return None
        return b**x.numerator
    if b < 0 or x.denominator > 64:
        return None
    root_num = int_root(b.numerator, x.denominator)
    root_den = int_root(b.denominator, x.denominator)
    if root_num is None or root_den is None:
        return None
    return fold_power(Fraction(root_num, root_den), Fraction(x.numerator))


def int_root(n: int, k: int) -> int | None:
    """Exact integer k-th root of n >= 0, or None."""
    if n < 2:
        return n
    r = int(round(float(n) ** (1 / k))) if n.bit_length() < 1000 else None
    if r is None:
        return None
    for cand in (r - 1, r, r + 1):
        if cand >= 0 and cand**k == n:
            return cand
    return None


def make_func(name: str, args: tuple[Expr, ...]) -> Expr:
    match name, args:
        case "abs", (Num(v),):
            return Num(abs(v))
        case "factorial", (Num(v),) if v.denominator == 1 and 0 <= v <= MAX_FOLD_FACTORIAL:
            return Num(Fraction(math.factorial(int(v))))
    return Func(name, args)


__all__ = ["CANON_VERSION", "Canonical", "canonicalize", "classify", "normalize", "serialize"]

"""Matrix methods: determinants, inverses, transpose, RREF, rank, null space,
eigenvalues and eigenvectors."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import sympy as sp

from stepsolve_core.solve.calculus import simplest
from stepsolve_core.solve.model import Aug, Disj, EigenPairs, Method, Problem, SolSet, Span, Step
from stepsolve_core.solve.render import latex
from stepsolve_core.solve.rowops import back_phase, pivot_columns, reduce

LAMBDA = sp.Symbol("lambda", real=True)
MAX_ADJUGATE = 3
MAX_COFACTOR = 4

Generator = Callable[[Problem], Method | None]


def _matrix(p: Problem) -> Any:
    o = p.obj
    m = o.matrix if hasattr(o, "matrix") else o.args[0]
    return sp.Matrix(m)


def _im(m: Any) -> Any:
    return sp.ImmutableMatrix(m)


def _sum(terms: list[Any]) -> Any:
    if not terms:
        return sp.Integer(0)
    return terms[0] if len(terms) == 1 else sp.Add(*terms, evaluate=False)


def _prod(*factors: Any) -> Any:
    return sp.Mul(*factors, evaluate=False)


# -- determinants --------------------------------------------------------------------


def det_formula_2x2(p: Problem) -> Method | None:
    m = _matrix(p)
    if m.shape != (2, 2):
        return None
    a, b, c, d = m
    expanded = sp.Add(_prod(a, d), -_prod(b, c) if b * c != 0 else 0, evaluate=False)
    steps = [
        Step("ad − bc", r"$\begin{vmatrix} a & b \\ c & d \end{vmatrix} = ad - bc$.", expanded),
        Step("Multiply out", "Evaluate the two products.", m.det()),
    ]
    return Method("formula_2x2", "The 2×2 formula", "Any 2×2 matrix.", p.obj, steps, m.det())


def det_sarrus(p: Problem) -> Method | None:
    m = _matrix(p)
    if m.shape != (3, 3):
        return None
    plus = [_prod(m[0, j], m[1, (j + 1) % 3], m[2, (j + 2) % 3]) for j in range(3)]
    minus = [_prod(m[0, j], m[1, (j - 1) % 3], m[2, (j - 2) % 3]) for j in range(3)]
    shown = sp.Add(*plus, *[-t for t in minus], evaluate=False)
    steps = [
        Step(
            "Rule of Sarrus",
            "Add the three down-right diagonal products and subtract the three down-left ones.",
            shown,
        ),
        Step("Add up", "Multiply out and add.", m.det()),
    ]
    return Method(
        "sarrus", "Rule of Sarrus", "3×3 matrices only; quick by hand.", p.obj, steps, m.det()
    )


def det_cofactor(p: Problem) -> Method | None:
    m = _matrix(p)
    n = m.rows
    if n < 3 or n > MAX_COFACTOR:
        return None
    zeros_row = [(sum(1 for x in m.row(i) if x == 0), "row", i) for i in range(n)]
    zeros_col = [(sum(1 for x in m.col(j) if x == 0), "column", j) for j in range(n)]
    _, axis, k = max(zeros_row + zeros_col, key=lambda t: (t[0], t[1] == "row", -t[2]))
    terms, values = [], []
    for t in range(n):
        i, j = (k, t) if axis == "row" else (t, k)
        entry = m[i, j]
        if entry == 0:
            continue
        sign = (-1) ** (i + j)
        minor = m.minor_submatrix(i, j)
        terms.append(_prod(sign * entry, sp.Determinant(_im(minor))))
        values.append(_prod(sign * entry, minor.det()))
    steps = [
        Step(
            f"Expand along {axis} {k + 1}",
            f"Pick the {axis} with the most zeros. Each entry times its signed minor "
            r"$(-1)^{i+j}M_{ij}$.",
            _sum(terms),
        ),
        Step("Evaluate the minors", "Each minor is a smaller determinant.", _sum(values)),
        Step("Add up", "Multiply and add.", m.det()),
    ]
    return Method(
        "cofactor",
        "Cofactor expansion",
        "Small matrices, especially with a row or column of zeros.",
        p.obj,
        steps,
        m.det(),
    )


def det_row_reduction(p: Problem) -> Method | None:
    m = _matrix(p)
    if m.rows < 3:
        return None
    sign = 1
    steps: list[Step] = []
    current = m
    for stage in reduce(m, "forward"):
        swaps = sum(1 for op in stage.ops if op.kind == "swap")
        sign *= (-1) ** swaps
        current = stage.matrix
        why = "Adding a multiple of one row to another keeps the determinant."
        if swaps:
            why += " Swapping two rows flips its sign."
        steps.append(Step(stage.title, why, sign * sp.Determinant(_im(current)), note=stage.note()))
    diag = [current[i, i] for i in range(current.rows)]
    product = _prod(sign, *diag) if sign != 1 else _prod(*diag)
    steps.append(
        Step(
            "Multiply the diagonal",
            "The determinant of a triangular matrix is the product of its diagonal.",
            product,
        )
    )
    steps.append(Step("Result", "Multiply out.", m.det()))
    return Method(
        "row_reduction",
        "Row reduction",
        "Bigger matrices: fewer multiplications than expanding.",
        p.obj,
        steps,
        m.det(),
    )


# -- inverses ------------------------------------------------------------------------


def inv_gauss_jordan(p: Problem) -> Method | None:
    m = _matrix(p)
    n = m.rows
    if m.det() == 0:
        return None
    aug = m.row_join(sp.eye(n))
    steps = [
        Step(
            "Augment with I",
            r"Row-reduce $[A \mid I]$; when the left becomes $I$, the right is $A^{-1}$.",
            Aug(aug, n),
            relation="setup",
        )
    ]
    current = aug
    for stage in reduce(aug, "jordan", n):
        current = stage.matrix
        steps.append(
            Step(stage.title, "Row operations.", Aug(current, n), "row_equiv", stage.note())
        )
    inv = current[:, n:]
    steps.append(
        Step(
            "Read off the inverse",
            r"The right half is $A^{-1}$ (check: $AA^{-1} = I$).",
            inv,
            relation="setup",
            claims=((_im(m) * _im(inv), sp.eye(n)),),
        )
    )
    return Method(
        "gauss_jordan",
        "Gauss-Jordan on [A | I]",
        "Any invertible matrix; the standard method for 3×3 and up.",
        p.obj,
        steps,
        inv,
    )


def inv_adjugate(p: Problem) -> Method | None:
    m = _matrix(p)
    n = m.rows
    if n > MAX_ADJUGATE or n < 3:
        return None
    det = m.det()
    if det == 0:
        return None
    cof = m.cofactor_matrix()
    adj = cof.T
    steps = [
        Step(
            "Determinant",
            "The inverse exists because this is not 0.",
            relation="note",
            note=rf"\det A = {latex(det)}",
            claims=((sp.Determinant(_im(m)), det),),
        ),
        Step(
            "Cofactor matrix",
            r"Entry $(i, j)$ is $(-1)^{i+j}$ times the minor $M_{ij}$.",
            relation="note",
            note=rf"C = {latex(_im(cof))}",
        ),
        Step(
            "Adjugate and divide",
            r"$A^{-1} = \frac{1}{\det A}\operatorname{adj} A$, where $\operatorname{adj} A = C^T$.",
            sp.MatMul(sp.Rational(1) / det, _im(adj), evaluate=False),
        ),
        Step("Multiply in", "Divide each entry.", m.inv()),
    ]
    return Method(
        "adjugate",
        "Adjugate formula",
        "3×3 matrices when you'd rather compute minors than row-reduce.",
        p.obj,
        steps,
        m.inv(),
    )


def inv_singular(p: Problem) -> Method | None:
    from stepsolve_core.solve.engine import NOT_INVERTIBLE  # noqa: PLC0415

    m = _matrix(p)
    det = m.det()
    if det != 0:
        return None
    steps = [
        Step(
            "Determinant",
            r"A matrix has an inverse exactly when its determinant is not 0.",
            NOT_INVERTIBLE,
            relation="setup",
            note=rf"\det A = {latex(sp.Determinant(_im(m)))} = 0",
            claims=((sp.Determinant(_im(m)), sp.Integer(0)),),
        )
    ]
    return Method(
        "determinant_zero",
        "Check the determinant",
        "Before inverting, check that an inverse exists.",
        p.obj,
        steps,
        NOT_INVERTIBLE,
    )


def inv_formula_2x2(p: Problem) -> Method | None:
    m = _matrix(p)
    if m.shape != (2, 2) or m.det() == 0:
        return None
    a, b, c, d = m
    det = m.det()
    swapped = _im([[d, -b], [-c, a]])
    steps = [
        Step(
            "Swap and negate",
            r"$\begin{pmatrix} a & b \\ c & d \end{pmatrix}^{-1} = \frac{1}{ad - bc}"
            r"\begin{pmatrix} d & -b \\ -c & a \end{pmatrix}$.",
            sp.MatMul(sp.Rational(1) / det, swapped, evaluate=False),
            note=rf"ad - bc = {latex(det)}",
        ),
        Step("Divide", "Divide each entry by the determinant.", m.inv()),
    ]
    return Method(
        "formula_2x2", "The 2×2 formula", "Any invertible 2×2 matrix.", p.obj, steps, m.inv()
    )


# -- transpose, RREF, rank, null space -------------------------------------------------


def transpose(p: Problem) -> Method | None:
    m = _matrix(p)
    steps = [Step("Swap rows and columns", "Row i of the result is column i of the matrix.", m.T)]
    return Method("transpose", "Rows become columns", "Any matrix.", p.obj, steps, m.T)


def _rref_steps(m: Any) -> tuple[list[Step], Any]:
    steps = []
    current = m
    for stage in reduce(m, "jordan"):
        current = stage.matrix
        steps.append(Step(stage.title, "Row operations.", current, "row_equiv", stage.note()))
    return steps, current


def rref_gauss_jordan(p: Problem) -> Method | None:
    m = _matrix(p)
    steps, current = _rref_steps(m)
    if not steps:
        return None
    return Method(
        "gauss_jordan",
        "Gauss-Jordan",
        "Clear each pivot's whole column as you go.",
        m,
        steps,
        current,
    )


def rref_two_phase(p: Problem) -> Method | None:
    m = _matrix(p)
    steps = []
    current = m
    for stage in reduce(m, "forward"):
        current = stage.matrix
        steps.append(
            Step(
                stage.title,
                "Forward phase: zeros below each pivot.",
                current,
                "row_equiv",
                stage.note(),
            )
        )
    for stage in back_phase(current):
        current = stage.matrix
        steps.append(
            Step(
                stage.title,
                "Backward phase: pivots to 1, zeros above.",
                current,
                "row_equiv",
                stage.note(),
            )
        )
    if not steps:
        return None
    return Method(
        "two_phase",
        "Gaussian elimination, then back-substitution",
        "Echelon form first (fewer fractions), then clean up from the bottom.",
        m,
        steps,
        current,
    )


def rank_row_reduction(p: Problem) -> Method | None:
    m = _matrix(p)
    steps = []
    current = m
    for stage in reduce(m, "forward"):
        current = stage.matrix
        steps.append(
            Step(
                stage.title,
                "Row operations don't change the rank.",
                current,
                "row_equiv",
                stage.note(),
            )
        )
    rank = sp.Integer(len(pivot_columns(current)))
    steps.append(
        Step(
            "Count the pivots",
            "The rank is the number of nonzero rows in echelon form.",
            rank,
            relation="setup",
        )
    )
    return Method("row_reduction", "Row reduce and count pivots", "Any matrix.", m, steps, rank)


def rank_determinant(p: Problem) -> Method | None:
    m = _matrix(p)
    if m.rows != m.cols or m.rows > 3:
        return None
    det = m.det()
    if det == 0:
        return None
    rank = sp.Integer(m.rows)
    steps = [
        Step(
            "Determinant",
            "A square matrix with nonzero determinant has full rank.",
            rank,
            relation="setup",
            note=rf"\det A = {latex(det)} \ne 0",
            claims=((sp.Determinant(_im(m)), det),),
        )
    ]
    return Method(
        "determinant_test",
        "Determinant test",
        "Small square matrices: one determinant answers it.",
        p.obj,
        steps,
        rank,
    )


def _null_basis(rref: Any) -> list[Any]:
    n = rref.cols
    pivots = pivot_columns(rref)
    free = [j for j in range(n) if j not in pivots]
    basis = []
    for f in free:
        v = sp.zeros(n, 1)
        v[f] = 1
        for i, c in enumerate(pivots):
            v[c] = -rref[i, f]
        basis.append(_im(v))
    return basis


def nullspace_rref(p: Problem) -> Method | None:
    m = _matrix(p)
    steps, current = _rref_steps(m)
    pivots = pivot_columns(current)
    free = [j for j in range(m.cols) if j not in pivots]
    basis = _null_basis(current)
    note = (
        r"\text{free variables: }" + ", ".join(f"x_{{{j + 1}}}" for j in free)
        if free
        else r"\text{no free variables}"
    )
    span = Span(tuple(basis))
    steps.append(
        Step(
            "Free variables give the basis",
            "Set one free variable to 1 and the others to 0, and solve for the pivots.",
            span,
            relation="setup",
            note=note,
            claims=tuple((_im(m) * v, sp.zeros(m.rows, 1)) for v in basis),
        )
    )
    return Method(
        "rref",
        "Row reduce, then solve Ax = 0",
        "Any matrix.",
        m,
        steps,
        span,
    )


# -- eigenvalues ---------------------------------------------------------------------


def _charpoly_steps(m: Any) -> tuple[list[Step], list[Any]]:
    n = m.rows
    shifted = _im(m - LAMBDA * sp.eye(n))
    poly = sp.expand(shifted.det())
    steps = [
        Step(
            "Characteristic equation",
            r"$\lambda$ is an eigenvalue exactly when $A - \lambda I$ is singular.",
            sp.Eq(sp.Determinant(shifted), 0, evaluate=False),
            relation="setup",
        ),
        Step(
            "Expand the determinant",
            "Multiply out to get a polynomial in λ.",
            sp.Eq(poly, 0, evaluate=False),
        ),
    ]
    factored = sp.factor(poly)
    if factored != poly:
        steps.append(
            Step(
                "Factor",
                "Factor the characteristic polynomial.",
                sp.Eq(factored, 0, evaluate=False),
            )
        )
    roots = list(sp.roots(sp.Poly(poly, LAMBDA)).keys())
    if not roots or len(roots) < len(sp.solve(poly, LAMBDA)):
        roots = sp.solve(poly, LAMBDA)
    roots = sorted({simplest(r) for r in roots}, key=sp.default_sort_key)
    steps.append(
        Step(
            "Solve",
            "The roots of the characteristic polynomial are the eigenvalues.",
            Disj(tuple(sp.Eq(LAMBDA, r, evaluate=False) for r in roots)),
        )
    )
    return steps, roots


def eig_characteristic(p: Problem) -> Method | None:
    m = _matrix(p)
    steps, roots = _charpoly_steps(m)
    final = SolSet(LAMBDA, tuple(roots))
    steps.append(Step("Eigenvalues", "List them.", final))
    return Method(
        "characteristic_polynomial",
        "Characteristic polynomial",
        r"Any square matrix: solve $\det(A - \lambda I) = 0$.",
        p.obj,
        steps,
        final,
    )


def eig_trace_det(p: Problem) -> Method | None:
    m = _matrix(p)
    if m.shape != (2, 2):
        return None
    tr, det = m.trace(), m.det()
    poly = LAMBDA**2 - tr * LAMBDA + det
    disc = sp.expand(tr**2 - 4 * det)
    roots = sorted(
        {simplest((tr + s * sp.sqrt(disc)) / 2) for s in (1, -1)}, key=sp.default_sort_key
    )
    steps = [
        Step(
            "Trace and determinant",
            r"For 2×2 matrices, $\det(A - \lambda I) = "
            r"\lambda^2 - (\operatorname{tr} A)\lambda + \det A$.",
            sp.Eq(poly, 0, evaluate=False),
            relation="setup",
            note=rf"\operatorname{{tr}} A = {latex(tr)},\quad \det A = {latex(det)}",
            claims=((sp.expand((m - LAMBDA * sp.eye(2)).det()), sp.expand(poly)),),
        ),
        Step(
            "Quadratic formula",
            r"$\lambda = \frac{\operatorname{tr} A \pm "
            r"\sqrt{(\operatorname{tr} A)^2 - 4\det A}}{2}$.",
            Disj(tuple(sp.Eq(LAMBDA, r, evaluate=False) for r in roots)),
        ),
    ]
    final = SolSet(LAMBDA, tuple(roots))
    steps.append(Step("Eigenvalues", "List them.", final))
    return Method(
        "trace_determinant",
        "Trace–determinant shortcut",
        "2×2 matrices: no determinant to expand.",
        p.obj,
        steps,
        final,
    )


def eig_triangular(p: Problem) -> Method | None:
    m = _matrix(p)
    if not (m.is_upper or m.is_lower):
        return None
    diag = sorted({m[i, i] for i in range(m.rows)}, key=sp.default_sort_key)
    final = SolSet(LAMBDA, tuple(diag))
    steps = [
        Step(
            "Read the diagonal",
            "A triangular matrix's eigenvalues are its diagonal entries.",
            final,
            relation="setup",
        )
    ]
    return Method(
        "triangular", "Triangular shortcut", "The matrix is triangular.", p.obj, steps, final
    )


def eigenvectors(p: Problem) -> Method | None:
    m = _matrix(p)
    n = m.rows
    steps, roots = _charpoly_steps(m)
    pairs = []
    for lam in roots:
        shifted = m - lam * sp.eye(n)
        rref = shifted.rref()[0]
        basis = _null_basis(rref)
        pairs.append((lam, Span(tuple(basis))))
        steps.append(
            Step(
                rf"Null space of $A - ({latex(lam)})I$",
                "Eigenvectors for λ solve (A − λI)v = 0: row reduce and read off the free "
                "variables.",
                relation="note",
                note=rf"{latex(_im(shifted))} \sim {latex(_im(rref))}",
                claims=tuple((_im(m) * v, lam * v) for v in basis),
            )
        )
    final = EigenPairs(tuple(pairs))
    steps.append(Step("Eigenvectors", "One basis per eigenvalue.", final, relation="setup"))
    return Method(
        "characteristic_polynomial",
        "Eigenvalues, then null spaces",
        "Any square matrix.",
        p.obj,
        steps,
        final,
    )


def _square(gens: list[Generator]) -> list[Generator]:
    def wrap(g: Generator) -> Generator:
        def run(p: Problem) -> Method | None:
            m = _matrix(p)
            return g(p) if m.rows == m.cols else None

        run.__name__ = g.__name__
        return run

    return [wrap(g) for g in gens]


METHODS: dict[str, list[Generator]] = {
    "determinant": _square([det_formula_2x2, det_sarrus, det_cofactor, det_row_reduction]),
    "inverse": _square([inv_singular, inv_formula_2x2, inv_gauss_jordan, inv_adjugate]),
    "transpose": [transpose],
    "rref": [rref_gauss_jordan, rref_two_phase],
    "rank": [rank_row_reduction, rank_determinant],
    "nullspace": [nullspace_rref],
    "eigenvalues": _square([eig_triangular, eig_trace_det, eig_characteristic]),
    "eigenvectors": _square([eigenvectors]),
}

__all__ = ["METHODS", "Aug"]

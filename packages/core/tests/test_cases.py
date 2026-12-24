# ruff: noqa: E501  (the case table reads better unwrapped)
"""Hand-written cases: the spellings MathLive, OCR, voice and students actually produce.

Each group lists inputs that are the same problem, so they must share one hash, plus the
problem kind. Every group must hash differently from every other group.
"""

from __future__ import annotations

import itertools

import pytest

from stepsolve_core import ParseError, canonicalize, parse

GROUPS: list[tuple[str, list[str]]] = [
    # --- indefinite integrals -------------------------------------------------------------
    ("indefinite_integral", [r"\int 2x\,dx", r"\int 2\cdot t\,dt", r"\int x\cdot 2\,dx",
                             "int 2x dx", r"\int 2 x \; d x", r"\int (2x)\,dx", r"\int x+x\,dx",
                             r"∫2x dx", r"\int 2u\,\mathrm{d}u"]),
    ("indefinite_integral", [r"\int x^2\,dx", r"\int x\cdot x\,dx", r"\int x^{2}\,dx",
                             r"\int t^2 dt", "∫x² dx", r"\int x**2 dx"]),
    ("indefinite_integral", [r"\int x e^{x}\,dx", r"\int e^x x\,dx", r"\int x\exp(x)\,dx",
                             r"\int x \cdot e^{x} \, dx"]),
    ("indefinite_integral", [r"\int \frac{1}{x}\,dx", r"\int x^{-1}\,dx", r"\int 1/x\,dx"]),
    ("indefinite_integral", [r"\int \sin x \cos x\,dx", r"\int \cos(x)\sin(x)\,dx",
                             r"\int \sin(\theta)\cos(\theta)\,d\theta"]),
    ("indefinite_integral", [r"\int \sqrt{x}\,dx", r"\int x^{1/2}\,dx", r"\int x^{\frac{1}{2}}\,dx",
                             "int sqrt(x) dx", r"\int √x dx"]),
    ("indefinite_integral", [r"\int \ln x\,dx", r"\int \ln(x)\,dx", "int ln x dx"]),
    ("indefinite_integral", [r"\int \frac{2x}{x^2+1}\,dx", r"\int 2x(x^2+1)^{-1}\,dx",
                             r"\int \frac{2x}{1+x^2}\,dx"]),
    ("indefinite_integral", [r"\int e^{2x}\,dx", r"\int \exp(2x)\,dx", r"\int e^{x\cdot 2}\,dx"]),
    ("indefinite_integral", [r"\int dx", r"\int 1\,dx", r"\int 1 dt"]),
    ("indefinite_integral", [r"\int \sin^2 x\,dx", r"\int (\sin x)^2\,dx", r"\int \sin(x)^2\,dx"]),
    ("indefinite_integral", [r"\int \arcsin x\,dx", r"\int \sin^{-1} x\,dx", "int asin(x) dx"]),
    ("indefinite_integral", [r"\int a x\,dx", r"\int x a\,dx"]),
    ("indefinite_integral", [r"\int (x+1)^2\,dx", r"\int (1+x)^{2}\,dx"]),
    ("indefinite_integral", [r"\int \frac{1}{\sqrt{1-x^2}}\,dx", r"\int (1-x^2)^{-1/2}\,dx"]),
    # --- definite integrals ---------------------------------------------------------------
    ("definite_integral", [r"\int_0^2 x^2\,dx", r"\int_{0}^{2} x^{2}\,dx", r"\int^2_0 t^2\,dt",
                           r"\int_0^2 x\cdot x\,dx", "∫_0^2 x² dx"]),
    ("definite_integral", [r"\int_0^{\pi} \sin x\,dx", r"\int_{0}^{\pi}\sin\theta\,d\theta",
                           r"\int_0^π \sin(u) du"]),
    ("definite_integral", [r"\int_0^1 e^{-x}\,dx", r"\int_{0}^{1} \frac{1}{e^x}\,dx"]),
    ("definite_integral", [r"\int_1^{\infty} \frac{1}{x^2}\,dx", r"\int_{1}^{\infty} x^{-2}\,dx",
                           r"\int_1^∞ 1/x^2 dx"]),
    ("definite_integral", [r"\int_{-1}^{1} |x|\,dx", r"\int_{-1}^1 \left|t\right|\,dt"]),
    ("definite_integral", [r"\int_0^a x\,dx", r"\int_0^a t\,dt"]),
    # --- derivatives ----------------------------------------------------------------------
    ("derivative", [r"\frac{d}{dx} x^2", r"\frac{d}{dx}\left(x^2\right)", "d/dx (x^2)",
                    r"\frac{d}{dt} t^2", r"\frac{\mathrm{d}}{\mathrm{d}x} x^{2}"]),
    ("derivative", [r"\frac{d}{dx}\left(x^3+\sin x\right)", r"\frac{d}{dx}(\sin x + x^3)",
                    "d/dx (sin(x) + x^3)"]),
    ("derivative", [r"\frac{d^2}{dx^2} x^4", r"\frac{d^{2}}{dx^{2}}\left(x^{4}\right)"]),
    ("derivative", [r"\frac{d}{dx} e^{x^2}", r"\frac{d}{dx}\exp(x^2)"]),
    ("derivative", [r"\frac{d}{dx} \ln(\cos x)", r"\frac{d}{dx}\ln\left(\cos(x)\right)"]),
    ("derivative", [r"\frac{d}{dx} x\sin x", r"\frac{d}{dx}(\sin(x)\cdot x)"]),
    ("derivative", [r"\frac{d}{dx} \frac{x}{x+1}", r"\frac{d}{dx} x(x+1)^{-1}"]),
    ("derivative", [r"\frac{d}{dx} \sqrt{x^2+1}", r"\frac{d}{dx}(x^2+1)^{1/2}"]),
    ("derivative", [r"\frac{d}{dx} \arctan x", r"\frac{d}{dx}\tan^{-1}(x)"]),
    ("derivative", [r"\frac{d}{dx} a x^2", r"\frac{d}{dx} x^2 a"]),
    # --- limits ---------------------------------------------------------------------------
    ("limit", [r"\lim_{x\to 0}\frac{\sin x}{x}", r"\lim_{x \to 0} \frac{\sin(x)}{x}",
               r"\lim_{t\rightarrow 0}\frac{\sin t}{t}", r"\lim_{x→0} sin(x)/x",
               r"\lim_{x\to0}\sin(x)\cdot x^{-1}"]),
    ("limit", [r"\lim_{x\to 0^+}\frac{1}{x}", r"\lim_{x\to 0^{+}} x^{-1}",
               r"\lim_{x\to0+}\frac1x"]),
    ("limit", [r"\lim_{x\to 0^-}\frac{1}{x}", r"\lim_{x\to 0^{-}} 1/x"]),
    ("limit", [r"\lim_{x\to\infty}\left(1+\frac{1}{x}\right)^x",
               r"\lim_{n\to\infty}(1+1/n)^n", r"\lim_{x\to∞}(1+x^{-1})^{x}"]),
    ("limit", [r"\lim_{x\to 2}\frac{x^2-4}{x-2}", r"\lim_{x\to2}\frac{-4+x^2}{-2+x}"]),
    ("limit", [r"\lim_{x\to -\infty} e^x", r"\lim_{x\to -∞} \exp(x)"]),
    # --- equations and systems -------------------------------------------------------------
    ("equation", ["x^2 = 4", "4 = x^2", "x^2-4=0", "0 = 4 - x^2", "-x^2+4=0", "t^2=4"]),
    ("equation", ["2x+3=7", "7=2x+3", "2x = 4 + 0", "2x-4=0"]),
    ("equation", [r"\sin x = \frac{1}{2}", r"\sin(x) = 1/2", r"\sin x - \frac{1}{2} = 0"]),
    ("equation", ["e^x = 5", r"\exp(x) = 5"]),
    ("system", ["x+y=3, x-y=1", "x-y=1, x+y=3", r"y+x=3 \\ x=1+y", "a+b=3, a-b=1"]),
    ("system", ["2x+y=5, x-y=1, x+y=3", "x+y=3, 2x+y=5, x-y=1"]),
    # --- matrices -------------------------------------------------------------------------
    ("determinant", [r"\det\begin{bmatrix}1&2\\3&4\end{bmatrix}",
                     r"\begin{vmatrix}1&2\\3&4\end{vmatrix}",
                     r"\det\left(\begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}\right)",
                     r"\det \begin{bmatrix} 1 & 2 \\ 3 & 4 \\ \end{bmatrix}"]),
    ("determinant", [r"\begin{vmatrix}a&b\\c&d\end{vmatrix}", r"\begin{vmatrix}p&q\\r&s\end{vmatrix}"]),
    ("inverse", [r"\begin{bmatrix}1&2\\3&4\end{bmatrix}^{-1}", r"\begin{pmatrix}1&2\\3&4\end{pmatrix}^{-1}"]),
    ("transpose", [r"\begin{bmatrix}1&2\\3&4\end{bmatrix}^T", r"\begin{bmatrix}1&2\\3&4\end{bmatrix}^{T}",
                   r"\begin{bmatrix}1&2\\3&4\end{bmatrix}^{\top}", r"\begin{bmatrix}1&2\\3&4\end{bmatrix}^\intercal"]),
    ("rref", [r"\operatorname{rref}\begin{bmatrix}1&2\\3&4\end{bmatrix}",
              r"rref(\begin{bmatrix}1&2\\3&4\end{bmatrix})"]),
    ("eigenvalues", [r"\operatorname{eig}\begin{bmatrix}2&0\\0&3\end{bmatrix}",
                     r"\operatorname{eigenvalues}\begin{bmatrix}2&0\\0&3\end{bmatrix}"]),
    ("rank", [r"\operatorname{rank}\begin{bmatrix}1&2&3\\2&4&6\end{bmatrix}"]),
    ("nullspace", [r"\operatorname{nullspace}\begin{bmatrix}1&2\\2&4\end{bmatrix}"]),
    ("matrix_expression", [r"\begin{bmatrix}1&2\\3&4\end{bmatrix}\begin{bmatrix}5\\6\end{bmatrix}",
                           r"\begin{bmatrix}1&2\\3&4\end{bmatrix}\cdot\begin{bmatrix}5\\6\end{bmatrix}"]),
    ("matrix_expression", [r"2\begin{bmatrix}1&0\\0&1\end{bmatrix}", r"\begin{bmatrix}1&0\\0&1\end{bmatrix}\cdot 2"]),
    ("matrix_expression", [r"\begin{bmatrix}1&2\\3&4\end{bmatrix}+\begin{bmatrix}0&1\\1&0\end{bmatrix}",
                           r"\begin{bmatrix}0&1\\1&0\end{bmatrix}+\begin{bmatrix}1&2\\3&4\end{bmatrix}"]),
    ("linear_system", [r"\begin{bmatrix}1&2\\3&4\end{bmatrix}\begin{bmatrix}x\\y\end{bmatrix}=\begin{bmatrix}5\\6\end{bmatrix}"]),
    # --- plain expressions ------------------------------------------------------------------
    ("expression", ["2(x+1)", "2x+2", "2+2x", "x+1+x+1", "(x+1)2", "2(1+x)"]),
    ("expression", [r"\frac12 x", "1/2x", r"\frac{x}{2}", "x/2", "0.5x", r"\frac{1}{2}x"]),
    ("expression", [r"\sin^2 x + \cos^2 x", r"\cos^2 x + \sin^2 x", r"(\sin x)^2+(\cos x)^2"]),
    ("expression", ["sinx cosx", r"\sin x \cos x", r"\sin(x)\cos(x)", r"\cos x\cdot\sin x"]),
    ("expression", [r"\log_2 8", r"\log_{2}(8)"]),
    ("expression", [r"\log x", r"\log_{10} x", r"\log(x)"]),
    ("expression", [r"\ln x", "ln(x)", r"\ln\left(x\right)"]),
    ("expression", ["|x||y|", r"\left|x\right| \cdot \left|y\right|", "|y||x|"]),
    ("expression", ["2^{10}", "1024", "2^5\\cdot 2^5", "32 \\cdot 32"]),
    ("expression", [r"\sqrt{16}", "4", "16^{1/2}", r"\sqrt[4]{256}", "8^{2/3}"]),
    ("expression", ["5!", "120"]),
    ("expression", [r"\pi r^2", r"r^2\pi", r"\pi \cdot r \cdot r"]),
    ("expression", ["x_1 + x_2", "x_2 + x_1", "x_{1}+x_{2}", "y_1 + y_2"]),
    ("expression", [r"\frac{x^2-1}{x-1}", r"(x^2-1)(x-1)^{-1}", r"\frac{-1+x^2}{-1+x}"]),
    ("expression", ["x^2 - 1"]),
    ("expression", ["(x-1)(x+1)", "(x+1)(x-1)"]),
    ("expression", ["x^2 y + y^2 z", "a^2 b + b^2 c"]),
    ("expression", ["-(x-1)", "1-x", "-x+1"]),
    ("expression", [r"\sqrt{x}\sqrt{x}", r"x^{1/2} x^{1/2}"]),
    ("expression", ["x^2 x^{-1}", r"x^2 \cdot \frac{1}{x}"]),
    ("expression", ["x", r"\theta", r"\alpha", "t"]),
    ("expression", ["e", r"\exp(1)"]),
    ("expression", ["xy", "x y", r"x \cdot y", "yx", r"y \times x", "x*y"]),
]  # fmt: skip

CASES = [(kind, src) for kind, srcs in GROUPS for src in srcs]


@pytest.mark.parametrize(("kind", "src"), CASES, ids=[s for _, s in CASES])
def test_parses_with_expected_kind(kind: str, src: str) -> None:
    assert canonicalize(parse(src)).kind == kind


@pytest.mark.parametrize(("kind", "srcs"), GROUPS, ids=[g[1][0] for g in GROUPS])
def test_group_shares_one_hash(kind: str, srcs: list[str]) -> None:
    keys = {src: canonicalize(parse(src)).key for src in srcs}
    assert len(set(keys.values())) == 1, keys


def test_groups_are_all_different() -> None:
    first = {srcs[0]: canonicalize(parse(srcs[0])).hash for _, srcs in GROUPS}
    clashes = [(a, b) for (a, ha), (b, hb) in itertools.combinations(first.items(), 2) if ha == hb]
    assert not clashes


def test_names_map_back_to_student_letters() -> None:
    c = canonicalize(parse(r"\int 2t\,dt"))
    assert c.names == {"v0": "t"}
    c = canonicalize(parse(r"\frac{d}{d\theta} \sin\theta"))
    assert c.names == {"v0": "theta"}


def test_bound_and_free_uses_of_one_letter_stay_apart() -> None:
    # The x inside the definite integral is bound; the x outside is free.
    a = canonicalize(parse(r"\int_0^1 x\,dx + x"))
    b = canonicalize(parse(r"\int_0^1 t\,dt + x"))
    c = canonicalize(parse(r"\int_0^1 x\,dx + t"))
    assert a.key == b.key == c.key


def test_definite_integral_with_free_parameter_keeps_it_free() -> None:
    assert canonicalize(parse(r"\int_0^a x\,dx")).names == {"v0": "a"}


ERRORS: list[tuple[str, int]] = [
    ("x +", 3),
    ("(x+1", 4),
    (r"\int x^2", 8),
    (r"\frac{1}", 8),
    (r"\foo x", 0),
    ("x $ 2", 2),
    (r"\int_0 x\,dx", 0),
    ("x = y = z", 6),
    (r"\begin{bmatrix}1&2\\3\end{bmatrix}", 0),
    (r"\begin{bmatrix}1&2\end{pmatrix}", 18),
    (r"\lim_{x} x", 7),
    ("f'(x)", 1),
    ("|x", 2),
    ("", 0),
    (r"\sqrt[0]{x}", 11),
    (r"\begin{bmatrix}1\end{bmatrix}^{x}", 29),
    ("2^", 2),
    (r"\operatorname{rref}(x)", 14),
]


@pytest.mark.parametrize(("src", "position"), ERRORS, ids=[s for s, _ in ERRORS])
def test_errors_point_at_the_problem(src: str, position: int) -> None:
    with pytest.raises(ParseError) as info:
        parse(src)
    assert info.value.position == position, info.value.message

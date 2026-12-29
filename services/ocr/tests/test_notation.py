"""The model's dialect becomes LaTeX our parser takes, without changing what it says."""

from __future__ import annotations

import pytest

from services.ocr.notation import plain
from stepsolve_core import canonicalize, parse


@pytest.mark.parametrize(
    ("model", "meant"),
    [
        (r"\operatorname* { l i m } _ { x \to 2 } x ^ { 2 }", r"\lim_{x\to 2} x^2"),
        (r"\underset { x \to 1 } { \operatorname* { l i m } } \, \frac { x } { 2 }",
         r"\lim_{x\to 1}\frac{x}{2}"),
        (r"\boldsymbol { x } + \boldsymbol { y } = \boldsymbol { 3 }", "x+y=3"),
        (r"\operatorname* { d e t } \left( \begin{matrix} { 1 } & { 2 } \\ { 3 } & { 4 } \\"
         r" \end{matrix} \right)", r"\det\begin{pmatrix}1&2\\3&4\end{pmatrix}"),
        (r"\left| \begin{matrix} { 3 } & { 1 } \\ { 2 } & { 5 } \\ \end{matrix} \right|",
         r"\begin{vmatrix}3&1\\2&5\end{vmatrix}"),
        (r"\begin{aligned} { \int _ { 0 } ^ { 1 } x \, d x } \\ \end{aligned}",
         r"\int_0^1 x\,dx"),
    ],
)  # fmt: skip
def test_spelling(model: str, meant: str) -> None:
    assert canonicalize(parse(plain(model))).hash == canonicalize(parse(meant)).hash


def test_misreadings_stay_misread() -> None:
    assert plain(r"3 \sqrt { 2 }") == r"3 \sqrt { 2 }"
    assert plain(r"\operatorname { q r s } x") == r"\operatorname { q r s } x"

"""Input built to hang, exhaust memory or crash the parser must fail fast and cleanly."""

from __future__ import annotations

import time

import pytest
import sympy as sp

from stepsolve_core import ParseError, canonicalize, parse
from stepsolve_core.to_sympy import to_sympy

FAST_S = 0.5


def timed(src: str) -> float:
    start = time.perf_counter()
    try:
        c = canonicalize(parse(src))
        to_sympy(parse(src))
        _ = c.hash
    except ParseError:
        pass
    return time.perf_counter() - start


@pytest.mark.parametrize(
    "src",
    [
        "2^{2^{2^{99}}}",
        "9^{9^{9^{9}}}",
        "10^{1000000}",
        "(10^{100})^{10^{100}}",
        "100000!",
        r"\frac{1}{0}",
        "0^{-1}",
        r"\sqrt[3]{" + "9" * 60 + "}",
        "x" * 1999,
        "+".join(["x"] * 600),
        r"\int " * 300 + "x" + r"\,dx" * 300,
    ],
)
def test_huge_or_degenerate_numbers_finish_fast(src: str) -> None:
    assert timed(src) < FAST_S


def test_deep_nesting_is_rejected_not_a_recursion_error() -> None:
    for src in ["(" * 1000 + "x" + ")" * 1000, "-" * 1000 + "x", "x^" * 600 + "x",
                r"\sqrt{" * 300 + "x" + "}" * 300, "|" * 500]:  # fmt: skip
        with pytest.raises(ParseError):
            parse(src)


def test_input_length_is_capped() -> None:
    with pytest.raises(ParseError, match="longer than"):
        parse("x+" * 1001)


def test_matrix_size_is_capped() -> None:
    row = " & ".join(["1"] * 11)
    with pytest.raises(ParseError, match="limited to"):
        parse(r"\begin{bmatrix}" + row + r"\end{bmatrix}")


def test_huge_powers_stay_unevaluated_in_sympy() -> None:
    obj = to_sympy(parse("2^{2^{99}}"))
    assert isinstance(obj, sp.Pow)


def test_nothing_is_evaluated_as_python() -> None:
    # Text that would do something if it reached eval() is just a parse error here.
    for src in ["__import__('os').system('true')", "().__class__", "lambda: 1", "x; y"]:
        with pytest.raises(ParseError):
            parse(src)

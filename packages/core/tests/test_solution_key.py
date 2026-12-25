"""The cache key: same problem as written -> same key; different letters -> different key."""

from __future__ import annotations

import re

from stepsolve_core import canonicalize, parse
from stepsolve_core.jobs import solution_key, solver_fingerprint


def key(latex: str, fp: str = "f" * 16) -> str:
    return solution_key(parse(latex), fp)


def test_reorderings_share_a_key() -> None:
    assert key("x^2+1") == key("1+x^2")
    assert key(r"\frac{d}{dx} x^2 \sin x") == key(r"\frac{d}{dx} \sin x \cdot x^2")
    assert key("x+y=3, x-y=1") == key("x-y=1, x+y=3")


def test_the_students_letters_are_kept() -> None:
    # The canonical hash treats these as one problem; the cache must not, since the
    # steps are written in the student's variable.
    a, b = r"\frac{d}{dx} x^2", r"\frac{d}{dt} t^2"
    assert canonicalize(parse(a)).hash == canonicalize(parse(b)).hash
    assert key(a) != key(b)
    assert key(r"\int_0^1 x\,dx") != key(r"\int_0^1 t\,dt")
    # Same letters, swapped roles: a different problem.
    assert key("x^2+y") != key("y^2+x")


def test_a_new_solver_means_new_keys() -> None:
    assert key("x+1", "a" * 16) != key("x+1", "b" * 16)


def test_fingerprint_is_stable_and_short() -> None:
    fp = solver_fingerprint()
    assert re.fullmatch(r"[0-9a-f]{16}", fp)
    assert solver_fingerprint() == fp
    assert re.fullmatch(r"[0-9a-f]{64}", solution_key(parse("x+1")))

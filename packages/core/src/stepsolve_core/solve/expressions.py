"""Plain expressions with no task (``x^2 + 2x + 1``): evaluate, simplify, factor, expand.

Each is one rewrite, checked for equality with the original; which one the student
wants depends on the question, so they are offered side by side.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import sympy as sp

from stepsolve_core.solve.model import Method, Problem, Step

Rewrite = tuple[str, str, str, str, Callable[[Any], Any]]

REWRITES: list[Rewrite] = [
    ("evaluate", "Evaluate", "Arithmetic with no variables.", "Work out the value.", sp.nsimplify),
    ("simplify", "Simplify", "Make it as short as possible.", "Cancel and combine.", sp.simplify),
    (
        "factor",
        "Factor",
        "Write it as a product.",
        "Factor completely over the rationals.",
        sp.factor,
    ),
    ("expand", "Expand", "Multiply everything out.", "Distribute every product.", sp.expand),
]


def _make(rewrite: Rewrite) -> Callable[[Problem], Method | None]:
    mid, name, when, why, f = rewrite

    def generate(p: Problem) -> Method | None:
        e = p.obj
        if mid == "evaluate" and e.free_symbols:
            return None
        if mid != "evaluate" and not e.free_symbols:
            return None
        out = f(e)
        if out == e:
            return None
        return Method(mid, name, when, e, [Step(name, why, out)], out)

    generate.__name__ = mid
    return generate


METHODS = [_make(r) for r in REWRITES]

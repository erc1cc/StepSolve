"""The typed golden set (golden/typed.json): read correctly, solved by the expected
methods, and every verified method's answer matches the expected answer."""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from typing import Any

import pytest
import sympy as sp

from stepsolve_core import parse
from stepsolve_core.solve.engine import build_problem, run, solve
from stepsolve_core.solve.model import SolSet, SysSol, Text, value
from stepsolve_core.solve.verify import EQUAL, equivalent, same_numbers
from stepsolve_core.to_sympy import to_sympy

GOLDEN = Path(__file__).resolve().parents[3] / "golden" / "typed.json"
CASES = json.loads(GOLDEN.read_text())["cases"]
P50_LIMIT_MS = 2000  # the "typed, cache miss" target from DESIGN.md


def _expr(src: str) -> Any:
    return to_sympy(parse(src))


def _matches(method_id: str, wanted: str) -> bool:
    return method_id == wanted or method_id.startswith(f"{wanted}_")


def _check_answer(p: Any, answer: Any, expected: dict[str, Any]) -> None:
    ((form, want),) = expected.items()
    if form == "value":
        got = value(answer.value if isinstance(answer, Text) else answer)
        assert equivalent(got, _expr(want))[0] == EQUAL, (got, want)
    elif form == "antiderivative":
        x = p.var
        assert equivalent(sp.diff(answer, x), sp.diff(_expr(want), x))[0] == EQUAL, (answer, want)
    elif form == "solutions":
        assert isinstance(answer, SolSet), answer
        assert same_numbers(list(answer.values), [_expr(w) for w in want]), (answer, want)
    elif form == "system":
        assert isinstance(answer, SysSol) and not answer.none, answer
        got = {str(k): v for k, v in answer.values}
        assert set(got) == set(want), (got, want)
        for name, w in want.items():
            assert equivalent(value(got[name]), _expr(w))[0] == EQUAL, (name, got[name], w)
    elif form == "matrix":
        assert equivalent(sp.Matrix(value(answer)), sp.Matrix(_expr(want)))[0] == EQUAL
    else:
        raise AssertionError(f"unknown answer form {form}")


def test_golden_set_is_well_formed() -> None:
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)), "duplicate ids"
    assert len(CASES) >= 60
    for c in CASES:
        for form, want in c.get("answer", {}).items():
            for src in (
                want
                if isinstance(want, list)
                else (want.values() if isinstance(want, dict) else [want])
            ):
                parse(src)  # every expected answer is itself readable
            assert form in {"value", "antiderivative", "solutions", "system", "matrix"}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_golden_case(case: dict[str, Any]) -> None:
    tree = parse(case["input"])
    p = build_problem(tree)
    assert p.kind == case["kind"]
    result = run(p)
    verified = [m.id for m, _ in result.methods]
    for wanted in case["methods"]:
        assert any(_matches(m, wanted) for m in verified), (
            f"{wanted} not verified; got {verified}; rejected {result.rejected}"
        )
    if "answer" in case:
        for m, _ in result.methods:
            _check_answer(p, m.answer, case["answer"])


def test_golden_json_output_and_speed() -> None:
    """The JSON the UI gets is complete, and solving meets the typed-input target."""
    times = []
    for case in CASES:
        t0 = time.perf_counter()
        out = solve(parse(case["input"]))
        times.append((time.perf_counter() - t0) * 1000)
        json.dumps(out)  # serializable
        assert out["methods"], case["id"]
        assert out["answer"]
        for m in out["methods"]:
            assert m["verified"] and m["steps"]
            for s in m["steps"]:
                assert s["rule"] and s["why"]
                assert s["latex"] or s["note"]
    p50 = statistics.median(times)
    assert p50 < P50_LIMIT_MS, f"p50 {p50:.0f} ms"

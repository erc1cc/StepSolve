"""Model-proposed methods: right ones are kept, anything wrong or malformed is dropped."""

from __future__ import annotations

from typing import Any

import pytest

from stepsolve_core import parse
from stepsolve_core.jobs import problem_key, solution_key
from stepsolve_core.solve.proposal import MAX_METHODS, check_proposal


def method(*steps: tuple[str, str] | dict[str, Any], **extra: Any) -> dict[str, Any]:
    out = []
    for s in steps:
        if isinstance(s, dict):
            out.append(s)
        else:
            rule, latex = s
            out.append({"rule": rule, "why": "because", "latex": latex, "relation": "equal"})
    return {"name": "A method", "when": "Always.", "steps": out, **extra}


def check(problem: str, *methods: dict[str, Any]) -> dict[str, Any]:
    return check_proposal(problem, {"methods": list(methods)})


def kept(result: dict[str, Any]) -> list[str]:
    return [m["id"] for m in result["methods"]]


def test_a_right_method_is_kept_with_the_models_math() -> None:
    r = check(r"\int x e^x\,dx", method(("Tabular method", r"x e^x - e^x + C"), based_on=1))
    (m,) = r["methods"]
    assert m["origin"] == "ai" and m["verified"] and m["based_on"] == 1
    assert m["steps"][0]["latex"] == r"x e^x - e^x"  # "+ C" is ours to add
    assert m["answer"].endswith("+ C")
    assert m["steps"][0]["checked"]


def test_a_wrong_step_drops_the_method() -> None:
    r = check(r"\int x e^x\,dx", method(("Oops", r"x e^x + e^x")))
    assert kept(r) == []
    assert "failed check" in r["rejected"][0]["reason"]


def test_a_right_answer_after_a_wrong_step_is_still_dropped() -> None:
    r = check(
        r"\frac{d}{dx} x^3",
        method(("Wrong", "2x^2"), ("Right answer", "3x^2")),
    )
    assert kept(r) == []


def test_substitution_note_is_written_by_sympy() -> None:
    r = check(
        r"\int 2x\cos(x^2)\,dx",
        method(
            ("Rewrite in u", r"\int \cos u\,du"),
            ("Integrate", r"\sin u"),
            ("Back-substitute", r"\sin(x^2)"),
            substitution={"variable": "u", "expression": "x^2"},
        ),
    )
    (m,) = r["methods"]
    assert m["steps"][0]["rule"] == "Substitute" and m["steps"][0]["latex"] is None
    assert m["steps"][0]["note"].startswith("u = x^{2}")
    assert "du = 2 x" in m["steps"][0]["note"]


@pytest.mark.parametrize(
    "sub",
    [
        {"variable": "x", "expression": "x^2"},  # already the problem's variable
        {"variable": "uu", "expression": "x^2"},
        {"variable": "u", "expression": "3"},  # not in terms of x
        "u = x^2",
    ],
)
def test_bad_substitutions_are_refused(sub: Any) -> None:
    r = check(r"\int 2x\cos(x^2)\,dx", method(("Integrate", r"\sin(x^2)"), substitution=sub))
    assert kept(r) == []


def test_equation_steps_and_solution_set() -> None:
    r = check(
        r"x^2-5x+6=0",
        method(
            ("Factor", "(x-2)(x-3)=0"),
            ("Zero product", "x-2=0, x-3=0"),
            ("Solve", "x=2, x=3"),
        ),
    )
    assert kept(r) == ["ai_1"]


def test_an_equation_answer_missing_a_root_is_dropped() -> None:
    r = check(r"x^2-5x+6=0", method(("Factor", "(x-2)(x-3)=0"), ("Solve", "x=2")))
    assert kept(r) == []


def test_squaring_needs_implies_then_filter() -> None:
    problem = r"\sqrt{x+2}=x"
    squared = {"rule": "Square", "why": "", "latex": "x+2=x^2", "relation": "implies"}
    roots = {"rule": "Solve", "why": "", "latex": "x=2, x=-1", "relation": "equal"}
    keep = {"rule": "Check", "why": "", "latex": "x=2", "relation": "filter"}
    assert kept(check(problem, method(squared, roots, keep))) == ["ai_1"]
    # Calling the squaring an equality is wrong (it adds x = -1): dropped.
    as_equal = {**squared, "relation": "equal"}
    assert kept(check(problem, method(as_equal, roots, keep))) == []


def test_system_needs_every_variable_at_the_end() -> None:
    problem = "x+y=3, x-y=1"
    good = method(
        ("Add", "2x=4, x-y=1"), ("Solve x", "x=2, x-y=1"), ("Back-substitute", "x=2, y=1")
    )
    assert kept(check(problem, good)) == ["ai_1"]
    partial = method(("Add", "2x=4, x-y=1"), ("Solve x", "x=2"))
    assert kept(check(problem, partial)) == []


def test_definite_integral_and_limit() -> None:
    assert kept(
        check(r"\int_0^1 x^2\,dx", method(("FTC", r"\frac{1}{3}-0"), ("Simplify", r"\frac13")))
    ) == ["ai_1"]
    assert kept(
        check(
            r"\lim_{x\to 2}\frac{x^2-4}{x-2}",
            method(("Cancel", r"\lim_{x\to 2}(x+2)"), ("Plug in", "4")),
        )
    ) == ["ai_1"]
    assert kept(check(r"\lim_{x\to 2}\frac{x^2-4}{x-2}", method(("Plug in", "5")))) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"methods": "nope"},
        {"methods": [{"name": "x", "when": "y", "steps": []}]},
        {"methods": [{"name": "", "when": "y", "steps": [{"rule": "r", "latex": "1"}]}]},
        {"methods": [{"name": "x" * 500, "when": "y", "steps": [{"rule": "r", "latex": "1"}]}]},
        {
            "methods": [
                {"name": "x", "when": "y", "steps": [{"rule": "r", "latex": "__import__('os')"}]}
            ]
        },
        {
            "methods": [
                {"name": "x", "when": "y", "steps": [{"rule": "r", "latex": r"\text{trust me} 2x"}]}
            ]
        },
        {
            "methods": [
                {
                    "name": "x",
                    "when": "y",
                    "steps": [{"rule": "r", "latex": "2x", "relation": "row_equiv"}],
                }
            ]
        },
        {
            "methods": [
                {
                    "name": "x",
                    "when": "y",
                    "steps": [{"rule": "r", "latex": "2x", "relation": "implies"}],
                }
            ]
        },
        {"methods": [{"name": "x", "when": "y", "steps": [{"rule": "r", "latex": "y = 2x"}]}]},
        "not even an object",
    ],
)
def test_malformed_proposals_are_rejected_not_raised(bad: Any) -> None:
    r = check_proposal(r"\frac{d}{dx} x^2", bad)
    assert r["methods"] == []


def test_at_most_two_methods_are_checked() -> None:
    good = method(("Power rule", "2x"))
    r = check(r"\frac{d}{dx} x^2", *[good] * 5)
    assert len(r["methods"]) == MAX_METHODS


def test_kinds_without_proposals() -> None:
    r = check(r"\det\begin{pmatrix}1&2\\3&4\end{pmatrix}", method(("Formula", "-2")))
    assert r["methods"] == [] and "no proposals" in r["rejected"][0]["reason"]


def test_problem_key_ignores_the_solver_but_keeps_letters() -> None:
    a, b, c = parse(r"\int x e^x dx"), parse(r"\int e^x x\,dx"), parse(r"\int t e^t dt")
    assert problem_key(a) == problem_key(b) != problem_key(c)
    assert problem_key(a) != solution_key(a)
    assert solution_key(a, "one") != solution_key(a, "two")


def test_schema_style_empty_fields_mean_none() -> None:
    r = check(
        r"\frac{d}{dx} x^2",
        method(("Power rule", "2x"), based_on=0, substitution={"variable": "", "expression": ""}),
    )
    (m,) = r["methods"]
    assert m["based_on"] is None and m["steps"][0]["rule"] == "Power rule"

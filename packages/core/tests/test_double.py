"""Double integrals: classification, each method, and that broken steps are caught."""

from __future__ import annotations

from typing import Any

import pytest
import sympy as sp

from stepsolve_core import parse
from stepsolve_core.canonical import classify
from stepsolve_core.solve import double
from stepsolve_core.solve.engine import build_problem, reference, run, solve
from stepsolve_core.solve.model import Method, Step
from stepsolve_core.solve.verify import Verifier, numeric_value

x, y = sp.symbols("x y", real=True)


def methods(src: str) -> dict[str, Any]:
    r = run(build_problem(parse(src)))
    return {m.id: m for m, _ in r.methods}


def test_classify() -> None:
    assert classify(parse(r"\int_0^1\int_0^x xy\,dy\,dx")) == "double_integral"
    assert classify(parse(r"\int_0^1 x\,dx")) == "definite_integral"
    assert classify(parse(r"\int x\,dx")) == "indefinite_integral"


@pytest.mark.parametrize(
    ("src", "error"),
    [
        (r"\int_0^1\int_0^1\int_0^1 xyz\,dz\,dy\,dx", "triple"),
        (r"\int_0^1\int xy\,dy\,dx", "bounds on both"),
        (r"\int_0^1\int_0^1 x\,dx\,dx", "different variables"),
    ],
)
def test_unsupported_shapes_say_why(src: str, error: str) -> None:
    out = solve(parse(src))
    assert error in out["error"]


def test_iint_gets_a_hint() -> None:
    with pytest.raises(Exception, match="separate integrals"):
        parse(r"\iint xy\,dA")


def test_numeric_value_of_nested_integrals() -> None:
    v = numeric_value(sp.Integral(sp.exp(y**2), (y, x, 1), (x, 0, 1)))
    assert v is not None and abs(v - sp.N((sp.E - 1) / 2, 20)) < 1e-15
    inner = numeric_value(sp.Integral(x * sp.Integral(y, (y, 0, x)), (x, 0, 1)))
    assert inner is not None and abs(inner - sp.Rational(1, 8)) < 1e-15


def test_iterated_and_swap_agree() -> None:
    found = methods(r"\int_0^1\int_0^x xy\,dy\,dx")
    assert {"iterated", "swap_order"} <= set(found)
    assert all(m.answer == sp.Rational(1, 8) for m in found.values())


def test_swap_rewrites_the_region() -> None:
    p = build_problem(parse(r"\int_0^1\int_{x^2}^{x} (x+y)\,dy\,dx"))
    new, _, _ = double.swapped(p.obj)
    assert new.limits == ((x, y, sp.sqrt(y)), (y, 0, 1))


def test_swap_is_the_only_way_for_e_to_the_y_squared() -> None:
    found = methods(r"\int_0^1\int_x^1 e^{y^2}\,dy\,dx")
    assert set(found) == {"swap_order"}
    assert sp.simplify(found["swap_order"].answer - (sp.E - 1) / 2) == 0


def test_polar_on_a_disk() -> None:
    found = methods(r"\int_{-1}^{1}\int_{-\sqrt{1-x^2}}^{\sqrt{1-x^2}} e^{-(x^2+y^2)}\,dy\,dx")
    assert set(found) == {"polar"}
    assert sp.simplify(found["polar"].answer - sp.pi * (1 - sp.exp(-1))) == 0


def test_polar_quarter_disk_range() -> None:
    p = build_problem(parse(r"\int_0^1\int_0^{\sqrt{1-x^2}} (x^2+y^2)\,dy\,dx"))
    new, rad, _, _ = double.to_polar(p.obj)
    assert rad == 1 and new.limits[1][1:] == (0, sp.pi / 2)


def test_product_on_a_rectangle() -> None:
    found = methods(r"\int_0^2\int_0^3 x^2 y\,dy\,dx")
    assert {"iterated", "swap_order", "product"} <= set(found)
    assert found["product"].answer == 12


def test_dx_dy_order() -> None:
    found = methods(r"\int_0^2\int_0^{y} y\,dx\,dy")
    assert found["iterated"].answer == sp.Rational(8, 3)


# -- broken methods never reach the student ------------------------------------------------


def _verify(src: str, m: Method) -> bool:
    p = build_problem(parse(src))
    return Verifier(p, reference(p)).verify(m).ok


def test_polar_without_the_jacobian_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    src = r"\int_0^1\int_0^{\sqrt{1-x^2}} (x^2+y^2)\,dy\,dx"
    real = double.to_polar

    def forgot_r(obj: Any) -> Any:
        new, rad, h, w = real(obj)
        return sp.Integral(sp.cancel(new.function / double.R), *new.limits), rad, h, w

    monkeypatch.setattr(double, "to_polar", forgot_r)
    p = build_problem(parse(src))
    assert not _verify(src, double.polar(p))
    assert "polar" not in methods(src)


def test_wrong_swapped_bounds_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    src = r"\int_0^1\int_0^x x\,dy\,dx"  # 1/3; the wrong bounds give 1/6
    real = double.swapped

    def backwards(obj: Any) -> Any:
        new, before, after = real(obj)
        (u, lo, hi), outer = new.limits
        return sp.Integral(new.function, (u, 0, lo), outer), before, after  # x from 0 to y

    monkeypatch.setattr(double, "swapped", backwards)
    assert "swap_order" not in methods(src)


def test_a_wrong_inner_step_is_rejected() -> None:
    src = r"\int_0^1\int_0^x xy\,dy\,dx"
    p = build_problem(parse(src))
    good = double.iterated(p)
    bad_steps = list(good.steps)
    i = next(k for k, s in enumerate(bad_steps) if s.relation != "note")
    s = bad_steps[i]
    bad_steps[i] = Step(s.rule, s.why, sp.Integral(x**2 / 2, (x, 0, 1)))  # wrong inside
    bad = Method(good.id, good.name, good.when, good.start, bad_steps, good.answer)
    assert not _verify(src, bad)


def test_json_output() -> None:
    out = solve(parse(r"\int_0^1\int_x^1 e^{y^2}\,dy\,dx"))
    assert out["kind"] == "double_integral"
    assert out["methods"][0]["id"] == "swap_order"
    assert all(s["checked"] for s in out["methods"][0]["steps"] if s["latex"])

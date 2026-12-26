"""Methods proposed by a language model, checked exactly like our own (phase 7).

A proposal is untrusted input, so it is treated like a student's: every piece of math
in it is LaTeX that goes through our own parser (never ``sympify``), becomes a chain of
states, and is checked step by step by ``Verifier``, inside the sandbox, against SymPy's
own answer. A method that fails anywhere is dropped. Each step is shown as the model
wrote it: it parsed, so it holds only commands our lexer knows, and the parse of
exactly that text is what was checked. Commands that print words (``\text``) are
refused, since our parser would read the letters as variables multiplied together.

The proposal shape (see ``stepsolve_ai.llm.SCHEMA``, which the model must follow)::

    {"methods": [{
        "name": "Tabular integration", "when": "...", "based_on": 2,   # 0: none
        "substitution": {"variable": "u", "expression": "x^2"},       # "" "": none
        "steps": [{"rule": "...", "why": "...", "latex": "...", "relation": "equal"}],
    }]}

The last step's state is the method's answer. Only kinds whose states are plain
expressions or equations take proposals (``stepsolve_core.jobs.PROPOSAL_KINDS``).
"""

from __future__ import annotations

import re
from typing import Any

import sympy as sp

from stepsolve_core.errors import ParseError
from stepsolve_core.jobs import PROPOSAL_KINDS
from stepsolve_core.parser import parse
from stepsolve_core.solve.calculus import Unsupported
from stepsolve_core.solve.engine import build_problem, reference
from stepsolve_core.solve.model import Disj, Method, Problem, SolSet, Step, Sys, SysSol
from stepsolve_core.solve.render import latex as sympy_latex
from stepsolve_core.solve.render import tex
from stepsolve_core.solve.verify import Verifier
from stepsolve_core.to_sympy import Converter
from stepsolve_core.tree import Eq, Expr, System

RELATIONS = frozenset({"equal", "implies", "filter"})
MAX_METHODS = 2
MAX_STEPS = 12
MAX_TEXT = {"name": 80, "when": 200, "rule": 80, "why": 400, "latex": 600}
_PLUS_C = re.compile(r"\s*\+\s*C\s*$")
_VARIABLE = re.compile(r"^[a-zA-Z]$")
_WORDS = re.compile(r"\\(?:text|mathrm|operatorname|mbox|textrm|textbf|mathbf|mathit)(?![a-zA-Z])")


class Rejected(Exception):
    """This proposed method can't be shown: malformed, unparseable or wrong."""


def check_proposal(problem_latex: str, proposal: Any) -> dict[str, Any]:
    """Verified methods from ``proposal`` as JSON for the UI, plus why the rest failed."""
    tree = parse(problem_latex)
    p = build_problem(tree)
    out: dict[str, Any] = {"methods": [], "rejected": []}
    if p.kind not in PROPOSAL_KINDS:
        out["rejected"].append({"id": "ai", "reason": f"no proposals for {p.kind}"})
        return out
    ref = reference(p)
    if ref is None:
        return out
    raw = proposal.get("methods") if isinstance(proposal, dict) else None
    if not isinstance(raw, list):
        out["rejected"].append({"id": "ai", "reason": "malformed proposal"})
        return out
    verifier = Verifier(p, ref)
    plus_c = p.kind == "indefinite_integral"
    for k, item in enumerate(raw[:MAX_METHODS]):
        mid = f"ai_{k + 1}"
        try:
            method, shown = build_method(p, mid, item)
        except Rejected as exc:
            out["rejected"].append({"id": mid, "reason": str(exc)})
            continue
        except (Unsupported, ArithmeticError, TypeError, ValueError, NotImplementedError) as exc:
            out["rejected"].append({"id": mid, "reason": f"{type(exc).__name__}: {exc}"})
            continue
        verdict = verifier.verify(method)
        if not verdict.ok:
            out["rejected"].append({"id": mid, "reason": f"failed check at {verdict.reason}"})
            continue
        hows = {c.step: c.how for c in verdict.checks}
        steps = [
            {
                "rule": s.rule,
                "why": s.why,
                "latex": None if s.relation == "note" else shown[i],
                "note": s.note,
                "checked": hows.get(i, ""),
            }
            for i, s in enumerate(method.steps)
        ]
        out["methods"].append(
            {
                "id": mid,
                "name": method.name,
                "when": method.when,
                "steps": steps,
                "step_count": len(steps),
                "answer": tex(method.answer, plus_c),
                "verified": True,
                "origin": "ai",
                "based_on": _based_on(item),
            }
        )
    return out


def build_method(p: Problem, mid: str, item: Any) -> tuple[Method, list[str | None]]:
    """A ``Method`` from one proposed method, and each step's LaTeX as it will be shown."""
    if not isinstance(item, dict):
        raise Rejected("not an object")
    name = _text(item, "name")
    when = _text(item, "when")
    raw_steps = item.get("steps")
    if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= MAX_STEPS:
        raise Rejected(f"needs 1 to {MAX_STEPS} steps")
    conv = Converter(real=True)
    steps: list[Step] = []
    shown: list[str | None] = []
    subs: dict[Any, Any] = {}
    sub = item.get("substitution")
    if isinstance(sub, dict) and not sub.get("variable") and not sub.get("expression"):
        sub = None  # the schema has no null: empty strings mean "no substitution"
    if sub is not None:
        note, u, g = _substitution(p, conv, sub)
        subs[u] = g
        steps.append(Step("Substitute", f"Let ${note}$.", relation="note", note=note))
        shown.append(None)
    for raw in raw_steps:
        if not isinstance(raw, dict):
            raise Rejected("a step is not an object")
        relation = raw.get("relation", "equal")
        if relation not in RELATIONS:
            raise Rejected(f"unknown relation {relation!r}")
        if relation != "equal" and p.kind != "equation":
            raise Rejected(f"{relation!r} steps are only for equations")
        source = _text(raw, "latex")
        if p.kind == "indefinite_integral":
            source = _PLUS_C.sub("", source)
        tree = _parse(source)
        state = _state(p, conv, tree)
        steps.append(Step(_text(raw, "rule"), _why(raw), state, relation))
        shown.append(source)  # parsed above: only commands our lexer knows can be in it
    answer = _answer(p, steps[-1].state)
    return Method(mid, name, when, p.obj, steps, answer, subs), shown


def _based_on(item: dict[str, Any]) -> int | None:
    """Which of the passages shown (1-based) the method follows; 0 or absent: none."""
    v = item.get("based_on")
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def _text(obj: dict[str, Any], key: str) -> str:
    v = obj.get(key)
    if not isinstance(v, str) or not v.strip():
        raise Rejected(f"missing {key}")
    v = v.strip()
    if len(v) > MAX_TEXT[key]:
        raise Rejected(f"{key} is too long")
    return v


def _why(obj: dict[str, Any]) -> str:
    v = obj.get("why", "")
    if not isinstance(v, str) or len(v) > MAX_TEXT["why"]:
        raise Rejected("malformed why")
    return v.strip()


def _parse(source: str) -> Expr:
    if _WORDS.search(source):
        raise Rejected("words inside the math")
    try:
        return parse(source)
    except ParseError as err:
        raise Rejected(f"can't read {source!r}: {err.message}") from err


def _substitution(p: Problem, conv: Converter, sub: Any) -> tuple[str, Any, Any]:
    """``u = g(x)`` for an integral. The note shown is ours, from SymPy, not the model's."""
    if p.kind != "indefinite_integral" and p.kind != "definite_integral":
        raise Rejected("substitutions are only for integrals")
    if not isinstance(sub, dict):
        raise Rejected("malformed substitution")
    var = sub.get("variable")
    if not isinstance(var, str) or not _VARIABLE.match(var):
        raise Rejected("the substitution needs a one-letter variable")
    if any(str(s) == var for s in p.symbols):
        raise Rejected(f"{var} is already in the problem")
    expr_src = sub.get("expression")
    if not isinstance(expr_src, str) or len(expr_src) > MAX_TEXT["latex"]:
        raise Rejected("malformed substitution")
    g = conv.convert(_parse(expr_src))
    if not isinstance(g, sp.Expr) or p.var not in g.free_symbols:
        raise Rejected("the substitution must be in terms of the integration variable")
    u = conv.symbol(var)
    x = p.var
    du = sp.diff(g, x)
    note = rf"{var} = {sympy_latex(g)},\quad d{var} = {sympy_latex(du)}\,d{sympy_latex(x)}"
    return note, u, g


def _state(p: Problem, conv: Converter, tree: Expr) -> Any:
    """The parsed step as a state of this kind of problem."""
    obj = conv.convert(tree)
    if p.kind in ("system", "linear_system"):
        if isinstance(tree, System):
            return Sys(tuple(obj))
        if isinstance(tree, Eq):
            return Sys((obj,))
        raise Rejected("each step of a system must be equations")
    if p.kind == "equation":
        if isinstance(tree, System):  # "x - 2 = 0, x - 3 = 0": any of them holds
            return Disj(tuple(obj))
        if isinstance(tree, Eq):
            return obj
        raise Rejected("each step of an equation must be an equation")
    if isinstance(tree, (Eq, System)):
        raise Rejected("this kind of problem has expressions as steps, not equations")
    return obj


def _answer(p: Problem, last: Any) -> Any:
    """The final state in the form SymPy's answer takes (a solution set for equations)."""
    if p.kind == "equation":
        eqs = last.eqs if isinstance(last, Disj) else (last,)
        values = []
        for e in eqs:
            if not (isinstance(e, sp.Eq) and e.lhs == p.var and p.var not in e.rhs.free_symbols):
                raise Rejected("the last step must list the solutions, like x = 2, x = 3")
            values.append(e.rhs)
        return SolSet(p.var, tuple(sorted(set(values), key=sp.default_sort_key)))
    if p.kind in ("system", "linear_system"):
        assert isinstance(last, Sys)
        pairs = []
        for e in last.eqs:
            if not (isinstance(e, sp.Eq) and isinstance(e.lhs, sp.Symbol)):
                raise Rejected("the last step must give each variable, like x = 2, y = 1")
            pairs.append((e.lhs, e.rhs))
        order = {s: i for i, s in enumerate(p.symbols)}
        if {s for s, _ in pairs} != set(p.symbols):
            raise Rejected("the last step must give every variable")
        return SysSol(tuple(sorted(pairs, key=lambda kv: order[kv[0]])))
    return last

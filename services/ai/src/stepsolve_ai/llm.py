"""Asking a language model for more methods.

``ClaudeModel`` calls Claude Haiku 5.5 through the Messages API, with structured
outputs, so the reply is JSON in ``SCHEMA``. Two ways to reach it (``LLM``):
``anthropic``, the Claude API with an API key (production), or ``bedrock``, Claude in
Amazon Bedrock on the ``bedrock-mantle`` endpoint, signed with AWS credentials, for an
AWS account that has been granted the model. Structured outputs only guarantee the
shape: every method is still parsed by our own parser and checked by SymPy in the
sandbox before anyone sees it (stepsolve_core.solve.proposal). ``FakeModel`` stands in
for tests and the local stack.

Bump ``PROMPT_VERSION`` whenever the prompt or schema changes: saved proposals are
filed under it, so a new prompt asks again instead of reusing old answers.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from stepsolve_rag.passages import Passage

log = logging.getLogger("stepsolve.ai")

PROMPT_VERSION = "p1"
MODEL = "claude-haiku-5-5"  # the Claude API's ID
BEDROCK_MODEL = "anthropic.claude-haiku-5-5"  # the same model on bedrock-mantle
MAX_TOKENS = 8000  # adaptive thinking counts toward this
PASSAGE_CHARS = 1800

_STEP = {
    "type": "object",
    "properties": {
        "rule": {"type": "string"},
        "why": {"type": "string"},
        "latex": {"type": "string"},
        "relation": {"type": "string", "enum": ["equal", "implies", "filter"]},
    },
    "required": ["rule", "why", "latex", "relation"],
    "additionalProperties": False,
}
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "methods": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "when": {"type": "string"},
                    "based_on": {"type": "integer"},
                    "substitution": {
                        "type": "object",
                        "properties": {
                            "variable": {"type": "string"},
                            "expression": {"type": "string"},
                        },
                        "required": ["variable", "expression"],
                        "additionalProperties": False,
                    },
                    "steps": {"type": "array", "items": _STEP},
                },
                "required": ["name", "when", "based_on", "substitution", "steps"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["methods"],
    "additionalProperties": False,
}

SYSTEM = """You write worked solutions for StepSolve, a math tutoring site. A student \
has entered a problem; the site has already found some methods. You suggest one or two \
other methods a teacher would actually show, in short steps.

Every step you write is parsed by a strict LaTeX parser and checked by a computer \
algebra system against the previous step. A method with any step that does not parse or \
does not follow is thrown away, so be exact.

How to write the math in "latex" (one state per step, no prose):
- Plain LaTeX: \\frac{a}{b}, x^{2}, \\sqrt{x}, \\sin x, \\ln x, e^{x}, \\pi, \\infty, \
\\cdot. Write multiplication explicitly when it could be misread.
- Integrals: \\int f(x)\\,dx or \\int_{a}^{b} f(x)\\,dx. Leave out "+ C".
- Limits: \\lim_{x\\to a} f(x). Derivatives: \\frac{d}{dx}\\left(f(x)\\right).
- Equations use "="; several equations that hold together, or alternatives for one \
equation, are separated by commas: "x-2=0, x-3=0".
- Never use \\text, \\mathrm, \\operatorname, \\Rightarrow, \\quad, "or", "and" or words.
- Each step must equal the previous one (relation "equal"). For an equation only: a \
step that may add solutions (squaring both sides, multiplying by an expression) is \
"implies", and the step that discards the extra solutions is "filter".
- The last step is the answer: for an integral, derivative or limit, the simplified \
result; for an equation, every solution as "x=2, x=3"; for a system, every variable as \
"x=2, y=1".

Integrals with a substitution: set "substitution" to the new variable and what it \
equals in terms of the old one (variable "u", expression "x^{2}"); steps may then be \
written in u, and the last step must be back in the original variable. Otherwise set \
both to "".

"rule" names the step in a few words; "why" says in one sentence why it is allowed. \
In "name", "when" and "why", wrap math in $...$. "based_on" is the number of the \
textbook passage the method follows, or 0. Do not repeat a method the site already has."""

KIND_WORDS = {
    "indefinite_integral": "an indefinite integral",
    "definite_integral": "a definite integral",
    "derivative": "a derivative",
    "limit": "a limit",
    "equation": "an equation to solve",
    "system": "a system of equations",
    "linear_system": "a system of linear equations",
}


@dataclass(frozen=True)
class Reply:
    proposal: dict[str, Any]
    input_tokens: int
    output_tokens: int
    model: str


class ModelError(Exception):
    """No usable proposal: refused, cut off, malformed, or the call failed. Tokens a
    failed call still used are billed, so they are kept for the spend record."""

    def __init__(self, message: str, input_tokens: int = 0, output_tokens: int = 0) -> None:
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class Model(Protocol):
    name: str

    def propose(
        self, latex: str, kind: str, existing: Sequence[str], passages: Sequence[Passage]
    ) -> Reply: ...


def user_message(
    latex: str, kind: str, existing: Sequence[str], passages: Sequence[Passage]
) -> str:
    lines = [f"Problem ({KIND_WORDS.get(kind, kind)}): ${latex}$", ""]
    if existing:
        lines.append("Methods the site already shows: " + "; ".join(existing) + ".")
    else:
        lines.append("The site has no method for this yet.")
    if passages:
        lines += ["", "Textbook passages that may help (cite one in based_on):"]
        for i, p in enumerate(passages, start=1):
            body = p.body if len(p.body) <= PASSAGE_CHARS else p.body[:PASSAGE_CHARS] + " …"
            lines += ["", f"[{i}] {p.book}, {p.section}: {p.title}", body]
    lines += ["", "Suggest one or two other methods as JSON."]
    return "\n".join(lines)


def client_from_env(
    provider: str = "anthropic", timeout: float = 40.0, max_retries: int = 2
) -> tuple[Any, str]:
    """An SDK client and the model ID to use with it.

    ``anthropic``: the Claude API. The key comes from ANTHROPIC_API_KEY (in production
    deploy.sh reads it from Parameter Store); without one, the client falls back to the
    SDK's own credential lookup, such as an ``ant auth login`` profile on a laptop.
    ``bedrock``: Claude in Amazon Bedrock, AWS credentials."""
    import anthropic  # noqa: PLC0415 - production only

    if provider == "bedrock":
        region = os.environ.get("LLM_REGION") or os.environ.get("AWS_DEFAULT_REGION", "us-east-2")
        client: Any = anthropic.AnthropicBedrockMantle(
            aws_region=region, timeout=timeout, max_retries=max_retries
        )
        return client, os.environ.get("LLM_MODEL", BEDROCK_MODEL)
    key = os.environ.get("ANTHROPIC_API_KEY") or None
    client = anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=max_retries)
    return client, os.environ.get("LLM_MODEL", MODEL)


def ask_json(
    client: Any,
    model: str,
    system: str,
    content: Any,
    schema: dict[str, Any],
    effort: str,
    max_tokens: int = MAX_TOKENS,
) -> tuple[dict[str, Any], int, int]:
    """One question answered as a JSON object in ``schema``, with the tokens it used."""
    try:
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        )
    except Exception as exc:  # noqa: BLE001 - any SDK or network error: no answer
        raise ModelError(f"{type(exc).__name__}: {exc}") from exc
    usage = resp.usage
    tokens_in = int(usage.input_tokens or 0) + int(
        getattr(usage, "cache_read_input_tokens", 0) or 0
    )
    tokens_in += int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    tokens_out = int(usage.output_tokens or 0)
    if resp.stop_reason != "end_turn":
        raise ModelError(f"stopped: {resp.stop_reason}", tokens_in, tokens_out)
    text = next((b.text for b in reversed(resp.content) if b.type == "text"), "")
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelError(f"not JSON: {exc}", tokens_in, tokens_out) from exc
    if not isinstance(answer, dict):
        raise ModelError("not an object", tokens_in, tokens_out)
    return answer, tokens_in, tokens_out


class ClaudeModel:
    def __init__(self, client: Any, model: str = MODEL, effort: str = "medium") -> None:
        self.client = client
        self.name = model
        self.effort = effort

    @staticmethod
    def from_env(provider: str = "anthropic") -> ClaudeModel:
        client, model = client_from_env(provider)
        return ClaudeModel(client, model, os.environ.get("LLM_EFFORT", "medium"))

    def propose(
        self, latex: str, kind: str, existing: Sequence[str], passages: Sequence[Passage]
    ) -> Reply:
        message = user_message(latex, kind, existing, passages)
        proposal, tokens_in, tokens_out = ask_json(
            self.client, self.name, SYSTEM, message, SCHEMA, self.effort
        )
        return Reply(proposal, tokens_in, tokens_out, self.name)


class FakeModel:
    """Canned proposals for a few problems (the local stack's examples and the tests);
    for anything else, a method that is deliberately wrong, so the local stack also
    shows a proposal being thrown away."""

    name = "fake"

    def __init__(self, replies: dict[str, dict[str, Any]] | None = None) -> None:
        self.replies = replies or {}
        self.calls: list[tuple[str, str]] = []

    def propose(
        self, latex: str, kind: str, existing: Sequence[str], passages: Sequence[Passage]
    ) -> Reply:
        self.calls.append((latex, kind))
        if latex in self.replies:
            return Reply(self.replies[latex], 1000, 400, self.name)
        demo = demo_for(latex)
        if demo is not None:
            return Reply(demo, 1000, 400, self.name)
        wrong = {
            "name": "A guess",
            "when": "Never: this one is wrong on purpose.",
            "based_on": 0,
            "substitution": {"variable": "", "expression": ""},
            "steps": [{"rule": "Guess", "why": "", "latex": "0", "relation": "equal"}],
        }
        return Reply({"methods": [wrong]}, 1000, 400, self.name)


def _m(name: str, when: str, steps: list[tuple[str, str, str]], based_on: int = 0,
       sub: tuple[str, str] = ("", "")) -> dict[str, Any]:  # fmt: skip
    return {
        "name": name,
        "when": when,
        "based_on": based_on,
        "substitution": {"variable": sub[0], "expression": sub[1]},
        "steps": [{"rule": r, "why": w, "latex": x, "relation": "equal"} for r, w, x in steps],
    }


def demo_for(latex: str) -> dict[str, Any] | None:
    """The canned proposal for a problem, however its LaTeX is spelled (the input box
    rewrites what is typed: ``e^x`` comes back as ``e^{x}``)."""
    from stepsolve_core import ParseError, parse  # noqa: PLC0415
    from stepsolve_core.jobs import problem_key  # noqa: PLC0415

    try:
        key = problem_key(parse(latex))
    except ParseError:
        return None
    for src, proposal in DEMO.items():
        if problem_key(parse(src)) == key:
            return proposal
    return None


# What the fake model says about some of the local stack's example problems.
DEMO: dict[str, dict[str, Any]] = {
    r"\int x e^x\,dx": {
        "methods": [
            _m(
                "Tabular integration",
                "A polynomial times $e^x$: differentiate one column, integrate the other.",
                [
                    (
                        "Tabular method",
                        "Differentiate $x$ to $1$ then $0$, integrate $e^x$ twice, and"
                        " combine the diagonals with alternating signs.",
                        r"x e^{x}-1\cdot e^{x}",
                    ),
                    ("Simplify", "Factor out $e^x$.", r"(x-1)e^{x}"),
                ],
                based_on=1,
            )
        ]
    },
    r"\int_0^{\pi} x \sin x\,dx": {
        "methods": [
            _m(
                "Tabular integration",
                "A polynomial times $\\sin x$: the table ends once $x$ is differentiated to $0$.",
                [
                    (
                        "Tabular method",
                        "Differentiate $x$, integrate $\\sin x$ twice, alternate the signs,"
                        " then evaluate from $0$ to $\\pi$.",
                        r"\left(-\pi\cos\pi+\sin\pi\right)-\left(-0\cdot\cos 0+\sin 0\right)",
                    ),
                    ("Evaluate", "$\\cos\\pi=-1$ and $\\sin\\pi=\\sin 0=0$.", r"\pi"),
                ],
                based_on=1,
            )
        ]
    },
    r"x+y=3, x-y=1": {
        "methods": [
            _m(
                "Add the two equations",
                "The $y$ terms have opposite signs, so adding the equations removes $y$.",
                [
                    ("Add", "Adding left sides and right sides keeps both true.", "2x=4, x-y=1"),
                    ("Divide by 2", "", "x=2, x-y=1"),
                    ("Back-substitute", "Put $x=2$ into the second equation.", "x=2, y=1"),
                ],
            )
        ]
    },
    r"x^2-5x+6=0": {
        "methods": [
            {
                **_m("Sum and product of roots", "A monic quadratic with small integer roots.", []),
                "steps": [
                    {
                        "rule": "Vieta",
                        "why": "Two numbers that add to $5$ and multiply to $6$ are $2$ and $3$.",
                        "latex": "(x-2)(x-3)=0",
                        "relation": "equal",
                    },
                    {
                        "rule": "Read off the roots",
                        "why": "A product is zero exactly when one factor is.",
                        "latex": "x=2, x=3",
                        "relation": "equal",
                    },
                ],
            }
        ]
    },
}

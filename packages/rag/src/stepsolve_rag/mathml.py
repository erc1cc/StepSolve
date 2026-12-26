"""MathML (as OpenStax writes it) -> LaTeX, close enough for a reader or a model.

The passages are read by the language model and shown to no one as math, so this aims
at faithful, compact LaTeX rather than a perfect round trip: the elements OpenStax uses
(rows, scripts, fractions, roots, under/over, tables) and its operator characters.
"""

from __future__ import annotations

from typing import Any

MATHML = "{http://www.w3.org/1998/Math/MathML}"

SYMBOLS = {
    "−": "-", "–": "-", "·": r"\cdot ", "×": r"\times ", "÷": r"\div ", "→": r"\to ",
    "⟶": r"\to ", "∞": r"\infty ", "π": r"\pi ", "θ": r"\theta ", "≤": r"\le ", "≥": r"\ge ",
    "≠": r"\ne ", "±": r"\pm ", "∫": r"\int ", "∑": r"\sum ", "∏": r"\prod ", "√": r"\sqrt ",
    "∈": r"\in ", "≈": r"\approx ", "′": "'", "″": "''", "∂": r"\partial ", "Δ": r"\Delta ",
    "α": r"\alpha ", "β": r"\beta ", "λ": r"\lambda ", "ε": r"\varepsilon ", "δ": r"\delta ",
    "φ": r"\varphi ", "ρ": r"\rho ", "σ": r"\sigma ", "μ": r"\mu ", "ω": r"\omega ",
    "∬": r"\iint ", "⇒": r"\Rightarrow ", "⋯": r"\cdots ", "…": r"\ldots ", "∘": r"\circ ",
    "\u2061": "", "\u2062": "", "\u200b": "", "\u2063": ",", "\u00a0": " ",
}  # fmt: skip

FUNCTIONS = frozenset(
    {
        "sin", "cos", "tan", "sec", "csc", "cot", "arcsin", "arccos", "arctan", "sinh",
        "cosh", "tanh", "ln", "log", "exp", "lim", "det",
    }
)  # fmt: skip


def to_latex(math: Any) -> str:
    """The LaTeX for one ``<m:math>`` element."""
    return " ".join(_node(math).split())


def _children(e: Any) -> list[str]:
    return [_node(c) for c in e]


def _row(e: Any) -> str:
    return "".join(_children(e))


def _group(s: str) -> str:
    return "{" + s + "}"


def _text(e: Any) -> str:
    raw = (e.text or "").strip()
    return "".join(SYMBOLS.get(ch, ch) for ch in raw)


def _node(e: Any) -> str:
    tag = str(e.tag).removeprefix(MATHML)
    kids = list(e)
    match tag:
        case "math" | "mrow" | "mstyle" | "mpadded" | "menclose" | "mtd" | "semantics":
            if tag == "semantics" and kids:
                return _node(kids[0])
            return _row(e)
        case "mi" | "mn":
            text = _text(e)
            return f"\\{text} " if text in FUNCTIONS else text
        case "mo":
            text = _text(e)
            return {"(": "(", ")": ")", "{": r"\{", "}": r"\}"}.get(text, text)
        case "mtext":
            text = _text(e)
            if text in FUNCTIONS:
                return f"\\{text} "
            return rf"\text{{{text}}}" if text.strip() and any(c.isalpha() for c in text) else text
        case "mspace" | "mphantom" | "annotation" | "annotation-xml":
            return " "
        case "msup" if len(kids) == 2:
            return f"{_group(_node(kids[0]))}^{_group(_node(kids[1]))}"
        case "msub" if len(kids) == 2:
            return f"{_group(_node(kids[0]))}_{_group(_node(kids[1]))}"
        case "msubsup" if len(kids) == 3:
            base, sub, sup = (_node(k) for k in kids)
            return f"{_group(base)}_{_group(sub)}^{_group(sup)}"
        case "munder" if len(kids) == 2:
            return f"{_node(kids[0])}_{_group(_node(kids[1]))}"
        case "mover" if len(kids) == 2:
            base, accent = _node(kids[0]), _node(kids[1]).strip()
            if accent in ("¯", "‾", "_"):
                return rf"\overline{{{base}}}"
            if accent in ("→", r"\to"):
                return rf"\vec{{{base}}}"
            return f"{base}^{_group(accent)}"
        case "munderover" if len(kids) == 3:
            base, under, over = (_node(k) for k in kids)
            return f"{base}_{_group(under)}^{_group(over)}"
        case "mfrac" if len(kids) == 2:
            return rf"\frac{_group(_node(kids[0]))}{_group(_node(kids[1]))}"
        case "msqrt":
            return rf"\sqrt{_group(_row(e))}"
        case "mroot" if len(kids) == 2:
            return rf"\sqrt[{_node(kids[1])}]{_group(_node(kids[0]))}"
        case "mfenced":
            open_, close = e.get("open", "("), e.get("close", ")")
            return f"{open_}{', '.join(_children(e))}{close}"
        case "mtable":
            rows = [" & ".join(_children(r)) for r in kids]
            return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"
        case "mtr" | "mlabeledtr":
            return " & ".join(_children(e))
    return _row(e)

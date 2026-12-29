"""The model's LaTeX dialect, rewritten the way the rest of StepSolve writes it.

Only spelling changes here ("\\operatorname* { l i m }" is "\\lim"): nothing that would
turn a misread formula into a right one.
"""

from __future__ import annotations

import re

NAMES = {"lim", "det", "sin", "cos", "tan", "cot", "sec", "csc", "ln", "log", "exp",
         "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh"}  # fmt: skip
FENCES = {("(", ")"): "pmatrix", ("[", "]"): "bmatrix", ("|", "|"): "vmatrix"}

_NAME = re.compile(r"\\(?:operatorname|mathrm|text)\s*\*?\s*\{\s*((?:[a-z]\s*)+)\}")
_BOLD = re.compile(r"\\(?:boldsymbol|mathbf|bm|displaystyle|textstyle)(?![a-zA-Z])")
_UNDER = re.compile(r"\\underset\s*\{([^{}]*)\}\s*\{\s*\\lim\s*\}")
_ALIGNED = re.compile(r"\\(?:begin|end)\s*\{\s*(?:aligned|array|gathered)\s*\}(?:\s*\{[lcr\s]*\})?")
_LAST_ROW = re.compile(r"\\\\\s*(?=\\end)")
_FENCED = re.compile(
    r"\\left\s*([(\[|])\s*\\begin\s*\{matrix\}((?:(?!\\begin).)*?)\\end\s*\{matrix\}\s*"
    r"\\right\s*([)\]|])",
    re.S,
)


def _name(m: re.Match[str]) -> str:
    word = re.sub(r"\s", "", m[1])
    return f"\\{word} " if word in NAMES else m[0]


def _fence(m: re.Match[str]) -> str:
    env = FENCES.get((m[1], m[3]))
    return f"\\begin{{{env}}}{m[2]}\\end{{{env}}}" if env else m[0]


def plain(latex: str) -> str:
    out = _BOLD.sub(" ", latex)
    out = _NAME.sub(_name, out)
    out = _UNDER.sub(r"\\lim_{\1}", out)
    if _ALIGNED.search(out):
        out = re.sub(r"\\\\\s*$", "", _ALIGNED.sub(" ", out).strip())
    out = _LAST_ROW.sub(" ", out)
    out = _FENCED.sub(_fence, out)
    return re.sub(r"\s+", " ", out).strip()

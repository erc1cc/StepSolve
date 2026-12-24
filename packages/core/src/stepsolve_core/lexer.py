"""Tokens from LaTeX (what MathLive, OCR and the voice step emit) or plain text.

Every token keeps its start and end offsets in the original input, so a parse error
can point at the exact characters that failed.
"""

from __future__ import annotations

from dataclasses import dataclass

from stepsolve_core.errors import ParseError

MAX_INPUT_CHARS = 2000

# Plain-text words recognised inside a run of letters, longest first, e.g. "sinx" -> sin, x.
WORDS = sorted(
    [
        "arcsin", "arccos", "arctan", "arcsec", "arccsc", "arccot",
        "asin", "acos", "atan",
        "sinh", "cosh", "tanh",
        "sin", "cos", "tan", "sec", "csc", "cot",
        "sqrt", "ln", "log", "exp", "abs", "det",
        "infinity", "inf", "pi",
        "lim", "int",
        "rref", "rank", "nullspace", "eigenvalues", "eigenvectors", "eig",
    ],
    key=len,
    reverse=True,
)  # fmt: skip

FUNC_WORDS = frozenset(
    {
        "arcsin", "arccos", "arctan", "arcsec", "arccsc", "arccot",
        "asin", "acos", "atan", "sinh", "cosh", "tanh",
        "sin", "cos", "tan", "sec", "csc", "cot",
        "ln", "log", "exp", "abs", "det",
    }
)  # fmt: skip
OP_WORDS = frozenset({"rref", "rank", "nullspace", "eigenvalues", "eigenvectors", "eig"})

GREEK = frozenset(
    {
        "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta",
        "vartheta", "iota", "kappa", "lambda", "mu", "nu", "xi", "rho", "sigma", "tau",
        "upsilon", "phi", "varphi", "chi", "psi", "omega",
        "Gamma", "Delta", "Theta", "Lambda", "Xi", "Sigma", "Phi", "Psi", "Omega",
    }
)  # fmt: skip

# LaTeX commands that only change spacing or sizing: dropped.
IGNORED_COMMANDS = frozenset(
    {
        "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
        "displaystyle", "textstyle", "quad", "qquad", "limits", "nolimits",
    }
)  # fmt: skip
IGNORED_SPACING = frozenset({",", ";", ":", "!", " ", ">"})

UNICODE = {
    "\u2212": "-", "\u2013": "-", "\u00b7": "*", "\u22c5": "*", "\u00d7": "*", "\u2217": "*",
    "\u00f7": "/", "\u2215": "/",
    "\u03c0": r"\pi ", "\u221e": r"\infty ", "\u221a": r"\sqrt ", "\u222b": r"\int ",
    "\u2192": r"\to ", "\u27f6": r"\to ",
    "\u00b2": "^2", "\u00b3": "^3", "\u2070": "^0", "\u00b9": "^1",
    "\u03b8": r"\theta ", "\u03b1": r"\alpha ", "\u03b2": r"\beta ", "\u03bb": r"\lambda ",
    "\u03c6": r"\phi ", "\u03bc": r"\mu ", "\u03c3": r"\sigma ", "\u03c9": r"\omega ",
    "\u2032": "'", "\u2019": "'", "\u00a0": " ", "\u2009": " ", "\u200b": "",
}  # fmt: skip

SINGLE_OPS = frozenset("+-*/^_=()[]{}|,!'&<>")


@dataclass(frozen=True, slots=True)
class Token:
    kind: str  # num | ident | func | const | op | cmd | opname | begin | end | eof
    text: str
    start: int
    end: int

    def is_op(self, *texts: str) -> bool:
        return self.kind == "op" and self.text in texts


def _normalize(src: str) -> tuple[str, list[int]]:
    """Replace unicode math with ASCII/LaTeX, keeping a map back to original offsets."""
    out: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(src):
        rep = UNICODE.get(ch, ch)
        out.append(rep)
        origin.extend([i] * len(rep))
    origin.append(len(src))
    return "".join(out), origin


def tokenize(src: str) -> list[Token]:
    if len(src) > MAX_INPUT_CHARS:
        raise ParseError(f"input is longer than {MAX_INPUT_CHARS} characters", MAX_INPUT_CHARS, 0)
    text, origin = _normalize(src)
    lexer = _Lexer(text, origin)
    return lexer.run()


class _Lexer:
    def __init__(self, text: str, origin: list[int]) -> None:
        self.s = text
        self.origin = origin
        self.i = 0
        self.word_start = 0
        self.out: list[Token] = []

    def emit(self, kind: str, value: str, start: int, end: int) -> None:
        self.out.append(Token(kind, value, self.origin[start], self.origin[end]))

    def fail(self, message: str, start: int, end: int) -> ParseError:
        a, b = self.origin[start], self.origin[min(end, len(self.s))]
        return ParseError(message, a, max(b - a, 1))

    def run(self) -> list[Token]:
        s = self.s
        while self.i < len(s):
            ch = s[self.i]
            start = self.i
            if ch.isspace():
                self.i += 1
            elif ch.isdigit() or (ch == "." and self.i + 1 < len(s) and s[self.i + 1].isdigit()):
                self.number()
            elif ch.isascii() and ch.isalpha():
                self.letters()
            elif ch == "\\":
                self.command()
            elif ch == "-" and s.startswith("->", self.i):
                self.i += 2
                self.emit("cmd", "to", start, self.i)
            elif ch == "*" and s.startswith("**", self.i):  # Python-style power
                self.i += 2
                self.emit("op", "^", start, self.i)
            elif ch in SINGLE_OPS:
                self.i += 1
                self.emit("op", ch, start, self.i)
            else:
                raise self.fail(f"unexpected character {ch!r}", start, start + 1)
        end = len(s)
        self.out.append(Token("eof", "", self.origin[end], self.origin[end]))
        return self.out

    def number(self) -> None:
        s, start = self.s, self.i
        while self.i < len(s) and s[self.i].isdigit():
            self.i += 1
        if self.i < len(s) and s[self.i] == "." and self.i + 1 < len(s) and s[self.i + 1].isdigit():
            self.i += 1
            while self.i < len(s) and s[self.i].isdigit():
                self.i += 1
        if self.i - start > 60:
            raise self.fail("number is too long", start, self.i)
        self.emit("num", s[start : self.i], start, self.i)

    def letters(self) -> None:
        s, start = self.s, self.i
        while self.i < len(s) and s[self.i].isascii() and s[self.i].isalpha():
            self.i += 1
        self.word_run(s[start : self.i], start)

    def word_run(self, run: str, start: int) -> None:
        """Split a run of letters into known words and single-letter variables."""
        j = 0
        while j < len(run):
            for w in WORDS:
                if run.startswith(w, j):
                    self.word(w, start + j, start + j + len(w))
                    j += len(w)
                    break
            else:
                self.emit("ident", run[j], start + j, start + j + 1)
                j += 1

    def word(self, w: str, start: int, end: int) -> None:
        if w in FUNC_WORDS:
            self.emit("func", w, start, end)
        elif w in OP_WORDS:
            self.emit("opname", w, start, end)
        elif w in ("pi",):
            self.emit("const", "pi", start, end)
        elif w in ("inf", "infinity"):
            self.emit("const", "oo", start, end)
        elif w in ("sqrt", "lim", "int"):
            self.emit("cmd", w, start, end)
        else:  # pragma: no cover - WORDS and the sets above agree
            raise self.fail(f"unknown word {w!r}", start, end)

    def braced_word(self) -> str:
        """Read ``{word}`` right after a command like \\operatorname. Sets ``word_start``."""
        s = self.s
        while self.i < len(s) and s[self.i].isspace():
            self.i += 1
        if self.i >= len(s) or s[self.i] != "{":
            raise self.fail("expected '{'", self.i, self.i + 1)
        close = s.find("}", self.i)
        if close < 0:
            raise self.fail("missing '}'", self.i, self.i + 1)
        raw = s[self.i + 1 : close]
        self.word_start = self.i + 1 + (len(raw) - len(raw.lstrip()))
        self.i = close + 1
        return raw.strip()

    def command(self) -> None:
        s, start = self.s, self.i
        self.i += 1
        if self.i >= len(s):
            raise self.fail("lone backslash", start, self.i)
        ch = s[self.i]
        if not ch.isalpha():
            self.i += 1
            if ch in IGNORED_SPACING:
                return
            if ch == "\\":
                self.emit("op", "\\\\", start, self.i)
            elif ch in "{}":
                self.emit("op", "(" if ch == "{" else ")", start, self.i)
            elif ch == "|":
                self.emit("op", "|", start, self.i)
            else:
                raise self.fail(f"unknown command \\{ch}", start, self.i)
            return
        while self.i < len(s) and s[self.i].isalpha():
            self.i += 1
        name = s[start + 1 : self.i]
        end = self.i
        if name in IGNORED_COMMANDS:
            # \left. and \right. are invisible delimiters
            if name in ("left", "right") and self.i < len(s) and s[self.i] == ".":
                self.i += 1
            return
        if name in GREEK:
            self.emit("ident", name, start, end)
        elif name == "pi":
            self.emit("const", "pi", start, end)
        elif name == "infty":
            self.emit("const", "oo", start, end)
        elif name in FUNC_WORDS:
            self.emit("func", name, start, end)
        elif name in ("frac", "dfrac", "tfrac", "cfrac"):
            self.emit("cmd", "frac", start, end)
        elif name in ("sqrt", "int", "lim"):
            self.emit("cmd", name, start, end)
        elif name in ("to", "rightarrow", "longrightarrow", "Rightarrow"):
            self.emit("cmd", "to", start, end)
        elif name in ("cdot", "times", "ast"):
            self.emit("op", "*", start, end)
        elif name == "div":
            self.emit("op", "/", start, end)
        elif name in ("top", "intercal"):
            self.emit("cmd", "top", start, end)
        elif name in ("lvert", "rvert", "vert", "mid"):
            self.emit("op", "|", start, end)
        elif name in ("lbrack", "rbrack"):
            self.emit("op", "[" if name == "lbrack" else "]", start, end)
        elif name in ("begin", "end"):
            env = self.braced_word()
            self.emit(name, env, start, self.i)
        elif name in ("operatorname", "mathrm", "text", "mathit", "textrm", "mathsf"):
            word = self.braced_word().replace(" ", "")
            word_start = self.word_start
            if not word:
                return
            if name == "mathsf" and word == "T":
                self.emit("cmd", "top", start, self.i)
            elif word.isascii() and word.isalpha():
                self.word_run(word, word_start)
            else:
                raise self.fail(f"can't read \\{name}{{{word}}}", start, self.i)
        elif name in ("iint", "iiint", "oint"):
            raise self.fail(
                f"write \\{name} as separate integrals with bounds, "
                r"like \int_0^1\int_0^x f\,dy\,dx",
                start,
                end,
            )
        else:
            raise self.fail(f"unknown command \\{name}", start, end)

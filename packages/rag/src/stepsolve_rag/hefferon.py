"""Hefferon's *Linear Algebra* LaTeX source -> passages.

Each source file is one section of a chapter ("Four.III Laplace's Formula"); its
``\\subsection``s are the subsections we cite. Kept: ``example`` environments whole,
``definition``/``theorem``/``lemma`` as rules, and the prose between them. Dropped:
the exercises (and their answers), figures, comments, index entries and labels.

The book defines its own macros (``\\colvec``, ``\\grstep``, the ``linsys`` and ``mat``
environments...). Those are rewritten to standard LaTeX, so the model reads ordinary
notation.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from stepsolve_rag.passages import (
    MAX_EXAMPLE_CHARS,
    MIN_CHARS,
    Passage,
    clean,
    split,
    tags,
)

URL = "https://hefferon.net/linearalgebra/"
RULE_ENVS = ("definition", "theorem", "lemma", "corollary")
DROP_ENVS = ("exercises", "answer", "center", "figure", "lstlisting", "proof", "tabular")
ROMAN = ("I", "II", "III", "IV", "V", "VI")

# Macros with one argument: \name{x} -> template with {0} for x.
ONE_ARG: dict[str, str] = {
    "colvec": r"\begin{pmatrix}{0}\end{pmatrix}",
    "rowvec": r"\begin{pmatrix}{0}\end{pmatrix}",
    "grstep": r"\xrightarrow{{0}}",
    "repeatedgrstep": r"\xrightarrow{{0}}",
    "deter": r"\det({0})",
    "set": r"\{{0}\}",
    "nbyn": r"{0}\times{0}",
    "trans": r"{{0}}^{T}",
    "adj": r"\operatorname{adj}({0})",
    "definend": "{0}",
    "highlight": "{0}",
    "textit": "{0}",
    "emph": "{0}",
    "textbf": "{0}",
    "hbox": r"\text{{0}}",
    "mbox": r"\text{{0}}",
    "smash": "{0}",
    "nearbyexample": "the example",
    "nearbytheorem": "the theorem",
    "nearbylemma": "the lemma",
    "nearbydefinition": "the definition",
    "nearbycorollary": "the corollary",
    "nearbyexercise": "the exercise",
    "index": "",
    "topic": "",
    "section": "",
    "chapter": "",
    "label": "",
    "cite": "",
    "ref": "",
    "includegraphics": "",
}
SIMPLE: dict[str, str] = {
    "suchthat": r"\mid ",
    "Re": r"\mathbb{R}",
    "R": r"\mathbb{R}",
    "C": r"\mathbb{C}",
    "zero": r"\vec{0}",
    "identity": "I",
    "sgn": r"\operatorname{sgn}",
    "swap": r"\leftrightarrow ",
    "partsitem": "\n- ",
    "recommended": "",
    "hfill": "",
    "puzzle": "",
    "answerasgiven": "",
    "noindent": "",
    "leavevmode": "",
    "Dash": "—",
    "spaceforemptycolumn": "",
}
ENVS: dict[str, str] = {
    "mat": "bmatrix",
    "amat": "bmatrix",
    "linsys": "aligned",
    "vmat": "vmatrix",
    "exparts": "",
    "exparts*": "",
}


def file_passages(
    tex: str, chapter: str, section_number: int, book: str, license_name: str, about: str = ""
) -> list[Passage]:
    """Passages of one source file. ``chapter`` is the book's word for it ("Four");
    ``section_number`` is 0 for a Topic (the short applied sections after a chapter);
    ``about`` is the chapter's name, which helps tag the passages' topics."""
    tex = _strip(tex)
    if section_number == 0:
        heading = _command_arg(tex, "topic")
        section = f"{chapter} Topic: {_title(heading)}"
    else:
        heading = _command_arg(tex, "section")
        section = f"{chapter}.{ROMAN[section_number - 1]} {_title(heading)}"
    out: list[Passage] = []

    def add(role: str, sub: str, body: str) -> None:
        body = clean(_plain(body))
        if len(body) < MIN_CHARS and role == "text":
            return
        topics, techniques = tags(section, sub, about)
        out.append(Passage(book, section, sub, role, body, URL, license_name, topics, techniques))

    parts = re.split(r"\\subsection\*?(?=\{)", tex)
    subs = [(_title(heading), parts[0])]
    for part in parts[1:]:
        arg, end = _braced(part, 0)
        subs.append((_title(arg), part[end:]))
    for k, (sub, body) in enumerate(subs, start=0):
        name = f"{section.split(' ', 1)[0]}.{k} {sub}" if k else sub
        prose: list[str] = []
        pos = 0
        for m in re.finditer(r"\\begin\{(example|" + "|".join(RULE_ENVS) + r")\}", body):
            if m.start() < pos:
                continue
            env = m.group(1)
            end = body.find(rf"\end{{{env}}}", m.end())
            if end < 0:
                break
            prose.append(body[pos : m.start()])
            inner = body[m.end() : end]
            if env == "example":
                add("example", name, inner[:MAX_EXAMPLE_CHARS])
            else:
                add("rule", name, f"{env.capitalize()}. {inner}")
            pos = end + len(rf"\end{{{env}}}")
        prose.append(body[pos:])
        for piece in split(clean(_plain("".join(prose)))):
            add("text", name, piece)
    return out


def _strip(tex: str) -> str:
    """Comments and the environments we leave out."""
    tex = re.sub(r"(?<!\\)%[^\n]*", "", tex)
    for env in DROP_ENVS:
        tex = re.sub(rf"\\begin\{{{env}\}}.*?\\end\{{{env}\}}", "", tex, flags=re.DOTALL)
    return tex


def _braced(s: str, i: int) -> tuple[str, int]:
    """The contents of the brace group starting at ``s[i]`` ("{"), and the index after it."""
    if i >= len(s) or s[i] != "{":
        return "", i
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{" and (j == 0 or s[j - 1] != "\\"):
            depth += 1
        elif s[j] == "}" and s[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
    return s[i + 1 :], len(s)


def _command_arg(tex: str, name: str) -> str:
    m = re.search(rf"\\{name}\*?(?:\[[^\]]*\])?(?=\{{)", tex)
    return _braced(tex, m.end())[0] if m else ""


def _title(raw: str) -> str:
    return " ".join(_plain(raw).replace("$", "").replace("{}", "").split())


def _replace_command(tex: str, name: str, render: Callable[[str], str]) -> str:
    pattern = re.compile(rf"\\{name}(?![a-zA-Z])\s*(?:\[[^\]]*\])?")
    out: list[str] = []
    pos = 0
    while m := pattern.search(tex, pos):
        out.append(tex[pos : m.start()])
        arg, end = _braced(tex, m.end())
        if name in ("hypertarget", "texorpdfstring"):  # {anchor or TeX}{text}: the text
            arg, end = _braced(tex, end)
        out.append(render(arg))
        pos = end
    out.append(tex[pos:])
    return "".join(out)


def _filler(template: str) -> Callable[[str], str]:
    return lambda arg: template.replace("{0}", arg)


def _literal(text: str) -> Callable[[re.Match[str]], str]:
    return lambda _m: text


def _plain(tex: str) -> str:
    """The book's macros as standard LaTeX; text-mode markup dropped."""
    for name, template in ONE_ARG.items():
        tex = _replace_command(tex, name, _filler(template))
    tex = _replace_command(tex, "hypertarget", lambda a: a)
    tex = _replace_command(tex, "texorpdfstring", lambda a: a)
    tex = _replace_command(tex, "nbym", lambda a: rf"{a}\times ")
    for name, repl in SIMPLE.items():
        tex = re.sub(rf"\\{name}(?![a-zA-Z])", _literal(repl), tex)
    for env, std in ENVS.items():
        open_ = rf"\\begin\{{{re.escape(env)}\}}(?:\[[^\]]*\])?(?:\{{[^}}]*\}})?"
        close = rf"\\end\{{{re.escape(env)}\}}"
        tex = re.sub(open_, rf"\\begin{{{std}}}" if std else "", tex)
        tex = re.sub(close, rf"\\end{{{std}}}" if std else "", tex)
    tex = re.sub(r"\\(begin|end)\{(equation|align|multline|gather)\*?\}", "$$", tex)
    tex = tex.replace(r"\(", "$").replace(r"\)", "$").replace("~", " ")
    tex = re.sub(r"\\item\b", "\n- ", tex)
    tex = re.sub(r"\$\$\s*\$\$", "", tex)
    return tex.replace("$$", "$")

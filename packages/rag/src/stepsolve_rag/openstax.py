"""OpenStax CNXML modules -> passages.

A module is one section of a book ("4.8 L'Hôpital's Rule"). From it we keep:

- worked examples (``<example>``: the problem and its solution), whole;
- rules and strategies (``<note class="theorem">`` and ``"problem-solving"``);
- the explanatory paragraphs, split into passages per subsection.

Left out: exercises and checkpoints (no worked solution), figures, tables, proofs and
the end-of-section summaries.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from defusedxml import ElementTree

from stepsolve_rag.mathml import MATHML
from stepsolve_rag.mathml import to_latex as mathml_latex
from stepsolve_rag.passages import (
    MAX_EXAMPLE_CHARS,
    MIN_CHARS,
    Passage,
    clean,
    split,
    tags,
)

CNXML = "{http://cnx.rice.edu/cnxml}"
RULE_NOTES = frozenset({"theorem", "problem-solving"})
SKIP_SECTIONS = re.compile(
    r"^(key concepts|key equations|chapter review|proof|section exercises)", re.IGNORECASE
)
SKIP_TAGS = frozenset({"figure", "media", "table", "exercise", "glossary", "metadata"})


def module_passages(
    xml: str, book: str, book_slug: str, number: str, license_name: str, chapter: str = ""
) -> list[Passage]:
    """Passages of one module. ``number`` is its place in the book, e.g. "4.8";
    ``chapter`` is the chapter's name, which helps tag the passages' topics."""
    root = ElementTree.fromstring(xml)
    title = _plain(root.find(f"{CNXML}title"))
    if title.lower() == "introduction":
        return []
    section = f"{number} {title}"
    url = f"https://openstax.org/books/{book_slug}/pages/{number.replace('.', '-')}-{slug(title)}"
    content = root.find(f"{CNXML}content")
    if content is None:
        return []
    out: list[Passage] = []

    def add(role: str, sub: str, body: str) -> None:
        body = clean(body)
        if len(body) < MIN_CHARS and role == "text":
            return
        topics, techniques = tags(section, sub, chapter)
        out.append(Passage(book, section, sub, role, body, url, license_name, topics, techniques))

    def walk(e: Any, sub: str, prose: list[str]) -> None:
        for child in e:
            tag = _tag(child)
            if tag == "section":
                heading = _plain(child.find(f"{CNXML}title"))
                if SKIP_SECTIONS.match(heading) or "exercises" in str(child.get("class", "")):
                    continue
                inner: list[str] = []
                walk(child, heading or sub, inner)
                _flush(add, heading or sub, inner)
            elif tag == "example":
                text, name = _example(child)
                if text:
                    add("example", name or sub, text[:MAX_EXAMPLE_CHARS])
            elif tag == "note":
                if child.get("class") in RULE_NOTES:
                    add("rule", _plain(child.find(f"{CNXML}title")) or sub, _block(child))
            elif tag == "para" or tag == "list" or tag == "equation":
                prose.append(_block(child))
            elif tag not in SKIP_TAGS and tag != "title":
                walk(child, sub, prose)

    top: list[str] = []
    walk(content, title, top)
    _flush(add, title, top)
    return out


def _flush(add: Any, sub: str, prose: list[str]) -> None:
    for piece in split("\n\n".join(p for p in prose if p.strip())):
        add("text", sub, piece)


def _example(e: Any) -> tuple[str, str]:
    problem = e.find(f".//{CNXML}problem")
    solution = e.find(f".//{CNXML}solution")
    if problem is None or solution is None:
        return "", ""
    name = _plain(problem.find(f"{CNXML}title"))
    text = f"Problem: {_block(problem, skip_title=True)}\n\nSolution: {_block(solution)}"
    return text, name


def _tag(e: Any) -> str:
    return str(e.tag).removeprefix(CNXML)


def _block(e: Any, skip_title: bool = False) -> str:
    """The text of an element, math as $LaTeX$, lists as lines."""
    parts: list[str] = []

    def visit(n: Any) -> None:
        if str(n.tag) == f"{MATHML}math":
            parts.append(f"${mathml_latex(n)}$")
        else:
            tag = _tag(n)
            if tag in SKIP_TAGS - {"exercise"} or (skip_title and tag == "title"):
                if n.tail:
                    parts.append(n.tail)
                return
            if tag in ("item",):
                parts.append("\n- ")
            if tag in ("para", "equation", "list", "title"):
                parts.append("\n")
            if tag == "newline":
                parts.append("\n")
            if n.text:
                parts.append(n.text)
            for c in n:
                visit(c)
            if tag in ("para", "equation", "title"):
                parts.append("\n")
        if n.tail:
            parts.append(n.tail)

    if e.text:
        parts.append(e.text)
    for c in e:
        visit(c)
    return clean("".join(parts))


def _plain(e: Any) -> str:
    return " ".join(_block(e).split()) if e is not None else ""


def slug(title: str) -> str:
    """OpenStax's page slug for a section title: "L’Hôpital’s Rule" -> "lhopitals-rule"."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z0-9\s-]", "", ascii_title.lower())
    return re.sub(r"[\s-]+", "-", words).strip("-")

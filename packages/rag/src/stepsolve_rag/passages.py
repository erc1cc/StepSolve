"""A passage of a book, and how passages are tagged and split.

Tags come from rules on the section and example titles, not from a model, so they are
the same on every run and a test can pin them. ``TECHNIQUES`` maps title phrases to the
solver's method ids (stepsolve_core.solve), which is how a SymPy method finds the
passage it cites.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

ROLES = ("example", "rule", "text")

# Passages longer than this are split at paragraph boundaries (about 300 words). Worked
# examples are kept whole up to MAX_EXAMPLE_CHARS, so a solution is never cut in half.
MAX_CHARS = 1800
MAX_EXAMPLE_CHARS = 4000
MIN_CHARS = 120  # shorter fragments (a stray sentence) are not worth a vector


@dataclass(frozen=True)
class Passage:
    book: str  # "OpenStax Calculus Volume 2"
    section: str  # "3.1 Integration by Parts"
    title: str  # the example's title, or the subsection's
    role: str  # one of ROLES
    body: str  # plain text, math as $LaTeX$
    url: str
    license: str
    topics: tuple[str, ...] = field(default=())  # problem kinds (canonical.classify)
    techniques: tuple[str, ...] = field(default=())  # solver method ids

    @property
    def id(self) -> str:
        key = "\0".join((self.book, self.section, self.title, self.role, self.body))
        return hashlib.sha256(key.encode()).hexdigest()[:24]

    def citation(self) -> dict[str, str]:
        """What the UI shows (and links to) for this passage."""
        return {
            "book": self.book,
            "section": self.section,
            "title": self.title,
            "url": self.url,
            "license": self.license,
        }


# -- tags ----------------------------------------------------------------------------

INTEGRALS = ("indefinite_integral", "definite_integral")

# (pattern on "section — title", topics). Checked in order; every match adds its topics.
TOPIC_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"limit|continuity|l.h.pital|indeterminate", ("limit",)),
    (r"derivative|differentiat|chain rule|tangent", ("derivative",)),
    (r"integra|antiderivative|substitution|partial fractions|area", INTEGRALS),
    (r"double integral|iterated integral|polar coordinates", ("double_integral",)),
    (r"taylor|maclaurin|power series", ("limit",)),
    (r"linear system|gauss|echelon|gauss.jordan", ("linear_system", "system")),
    (r"determinant|laplace|cramer|permutation expansion", ("determinant",)),
    (r"cramer", ("linear_system",)),
    (r"inverse", ("inverse",)),
    (r"eigen|characteristic|diagonaliz", ("eigenvalues", "eigenvectors")),
    (r"matrix multiplication|matrix operations|scalar products", ("matrix_expression",)),
)

TECHNIQUE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"integration by parts|integration-by-parts", ("by_parts",)),
    (r"trigonometric substitution", ("trig_substitution",)),
    (r"(?<!trigonometric )substitution(?! for definite)", ("u_substitution",)),
    (r"substitution for definite", ("u_substitution",)),
    (r"trigonometric integrals|powers of sin|powers of tan", ("trig_identities",)),
    (r"partial fractions", ("partial_fractions",)),
    (r"basic integration formulas|antiderivative|fundamental theorem", ("basic",)),
    (r"l.h.pital", ("lhopital",)),
    (r"limit laws|evaluating limits", ("direct_substitution", "factor_cancel", "conjugate")),
    (r"limits at infinity|end behavior", ("highest_power",)),
    (r"taylor|maclaurin", ("taylor_series",)),
    (r"defining the derivative|derivative of a function at a point", ("limit_definition",)),
    (r"differentiation rules|the basic rules|power rule", ("basic_rules",)),
    (r"product rule|differentiation rules", ("product_rule", "product_with_negative_power")),
    (r"quotient rule|differentiation rules", ("quotient_rule", "simplify_first")),
    (r"chain rule", ("chain_rule",)),
    (r"logarithmic differentiation", ("log_differentiation",)),
    (r"iterated integrals|rectangular regions", ("iterated", "product")),
    (r"changing the order of integration", ("swap_order",)),
    (r"double integrals in polar|polar rectangular", ("polar",)),
    (r"gauss's method|gaussian elimination", ("elimination", "two_phase", "row_reduction")),
    (r"gauss.jordan|reduced echelon", ("gauss_jordan", "rref", "row_reduction")),
    (r"cramer", ("cramer",)),
    (r"laplace", ("cofactor",)),
    (r"properties of determinants|permutation expansion", ("formula_2x2", "triangular")),
    (r"inverses", ("inverse_matrix", "gauss_jordan", "adjugate")),
    (r"eigenvalues and eigenvectors", ("characteristic_polynomial", "trace_determinant")),
)


def tags(section: str, title: str, chapter: str = "") -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(topics, techniques) for a passage, from where it sits and what it is called.
    The chapter's name counts for topics only ("Determinants" makes every passage of
    that chapter about determinants; it names no one technique)."""
    text = f"{section} — {title}".lower().replace("’", "'")
    topics: list[str] = []
    techniques: list[str] = []
    for pattern, found in TOPIC_RULES:
        if re.search(pattern, f"{text} — {chapter.lower()}"):
            topics += [t for t in found if t not in topics]
    for pattern, found in TECHNIQUE_RULES:
        if re.search(pattern, text):
            techniques += [t for t in found if t not in techniques]
    return tuple(topics), tuple(techniques)


# -- splitting -----------------------------------------------------------------------


def split(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Paragraph-sized pieces of at most ``limit`` characters (a paragraph longer than
    that is cut at sentence ends)."""
    pieces: list[str] = []
    current = ""
    for para in _paragraphs(text, limit):
        if current and len(current) + len(para) + 2 > limit:
            pieces.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        pieces.append(current)
    return pieces


def _paragraphs(text: str, limit: int) -> list[str]:
    out: list[str] = []
    for para in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not para:
            continue
        while len(para) > limit:
            cut = para.rfind(". ", 0, limit)
            cut = cut + 1 if cut > limit // 3 else limit
            out.append(para[:cut].strip())
            para = para[cut:].strip()
        if para:
            out.append(para)
    return out


def clean(text: str) -> str:
    """Collapse runs of spaces and blank lines."""
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()

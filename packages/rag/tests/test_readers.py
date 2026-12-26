"""The book readers, tags and splitting, on the bundled sample files and small snippets."""

from __future__ import annotations

import math

import pytest
from defusedxml import ElementTree

from stepsolve_rag import hefferon
from stepsolve_rag.embed import DIMENSIONS, HashEmbedder
from stepsolve_rag.ingest import corpus_version, sample_corpus
from stepsolve_rag.mathml import to_latex
from stepsolve_rag.openstax import slug
from stepsolve_rag.passages import MAX_CHARS, split, tags
from stepsolve_rag.sources import HEFFERON, OPENSTAX, pins

M = 'xmlns:m="http://www.w3.org/1998/Math/MathML"'


def mml(body: str) -> str:
    return to_latex(ElementTree.fromstring(f"<m:math {M}>{body}</m:math>"))


def test_mathml_fractions_scripts_and_limits() -> None:
    frac = "<m:mfrac><m:mi>x</m:mi><m:mn>2</m:mn></m:mfrac>"
    assert mml(frac) == r"\frac{x}{2}"
    assert mml("<m:msup><m:mi>x</m:mi><m:mn>2</m:mn></m:msup>") == "{x}^{2}"
    lim = (
        "<m:munder><m:mtext>lim</m:mtext><m:mrow><m:mi>x</m:mi><m:mo>→</m:mo>"
        "<m:mn>0</m:mn></m:mrow></m:munder><m:mi>x</m:mi>"
    )
    assert mml(lim) == r"\lim _{x\to 0}x"
    assert mml("<m:mi>x</m:mi><m:mo>−</m:mo><m:mn>1</m:mn>") == "x-1"
    assert mml("<m:msqrt><m:mi>x</m:mi></m:msqrt>") == r"\sqrt{x}"


def test_openstax_page_slugs() -> None:
    assert slug("L’Hôpital’s Rule") == "lhopitals-rule"
    assert slug("Integrals Resulting in Inverse Trigonometric Functions") == (
        "integrals-resulting-in-inverse-trigonometric-functions"
    )
    assert slug("Sums, Differences, and Products") == "sums-differences-and-products"


def test_sample_corpus_keeps_examples_rules_and_citations() -> None:
    ps = sample_corpus()
    calc = [p for p in ps if p.book.startswith("OpenStax")]
    examples = [p for p in calc if p.role == "example"]
    assert len(examples) == 7  # every worked example in 3.1 Integration by Parts
    assert all(p.body.startswith("Problem:") and "Solution:" in p.body for p in examples)
    assert any(p.role == "rule" and "uv" in p.body for p in calc)
    assert all(p.techniques == ("by_parts",) for p in calc)
    assert {"indefinite_integral", "definite_integral"} <= set(calc[0].topics)
    assert (
        calc[0].url == "https://openstax.org/books/calculus-volume-2/pages/3-1-integration-by-parts"
    )
    assert calc[0].license == "CC BY-NC-SA 4.0"
    assert all(len(p.body) <= 4000 for p in ps)
    # Exercises and summaries are left out.
    assert not any("Key Concepts" in p.title or p.title.startswith("Section") for p in ps)
    cramer = [p for p in ps if p.book.startswith("Hefferon")]
    assert cramer and all(p.section == "Four Topic: Cramer's Rule" for p in cramer)
    assert all("cramer" in p.techniques and "determinant" in p.topics for p in cramer)
    assert all(r"\topic" not in p.body and "begin{exercises}" not in p.body for p in cramer)
    assert len({p.id for p in ps}) == len(ps)


def test_hefferon_macros_become_standard_latex() -> None:
    tex = r"""\section{Solving Linear Systems}
\subsection{Gauss's Method}
Some prose that is long enough to keep as a passage of its own, because it explains
what the method does and why it works, which is what a reader wants.
\begin{example}
Solve \( \colvec{1 \\ 2} \grstep{2\rho_1+\rho_2} \colvec{1 \\ 4} \) in \Re.\index{x}
\begin{linsys}{2}
x &+ &y &= &1
\end{linsys}
\end{example}
\begin{exercises}
\item An exercise that must not appear.
\end{exercises}
"""
    ps = hefferon.file_passages(tex, "One", 1, "Hefferon, Linear Algebra", "CC BY-SA 2.5")
    (ex,) = [p for p in ps if p.role == "example"]
    assert ex.section == "One.I Solving Linear Systems"
    assert ex.title == "One.I.1 Gauss's Method"
    assert r"\begin{pmatrix}1 \\ 2\end{pmatrix}" in ex.body
    assert r"\xrightarrow{2\rho_1+\rho_2}" in ex.body
    assert r"\mathbb{R}" in ex.body and r"\index" not in ex.body
    assert r"\begin{aligned}" in ex.body
    assert "elimination" in ex.techniques
    assert not any("must not appear" in p.body for p in ps)


@pytest.mark.parametrize(
    ("section", "title", "chapter", "topic", "technique"),
    [
        (
            "3.1 Integration by Parts",
            "Using Integration by Parts",
            "",
            "definite_integral",
            "by_parts",
        ),
        ("3.3 Trigonometric Substitution", "x", "", "indefinite_integral", "trig_substitution"),
        (
            "5.5 Substitution",
            "Substitution for Definite Integrals",
            "",
            "definite_integral",
            "u_substitution",
        ),
        ("4.8 L’Hôpital’s Rule", "Applying L’Hôpital’s Rule", "", "limit", "lhopital"),
        ("3.6 The Chain Rule", "Deriving the Chain Rule", "", "derivative", "chain_rule"),
        ("Four Topic: Cramer's Rule", "Cramer's Rule", "", "linear_system", "cramer"),
        ("Four.I Definition", "Four.I.1 Exploration", "Determinants", "determinant", None),
    ],
)
def test_tags(section: str, title: str, chapter: str, topic: str, technique: str | None) -> None:
    topics, techniques = tags(section, title, chapter)
    assert topic in topics
    if technique is None:
        assert techniques == ()
    else:
        assert technique in techniques
    if technique == "u_substitution":
        assert "trig_substitution" not in techniques


def test_trig_substitution_is_not_u_substitution() -> None:
    _, techniques = tags("3.3 Trigonometric Substitution", "Integrating Expressions")
    assert techniques == ("trig_substitution",)


def test_split_respects_the_limit_and_keeps_order() -> None:
    paras = [f"Paragraph {i}. " + "word " * 120 for i in range(10)]
    pieces = split("\n\n".join(paras))
    assert all(len(p) <= MAX_CHARS for p in pieces)
    assert "".join(pieces).count("Paragraph") == 10
    assert pieces[0].startswith("Paragraph 0")
    long = "A sentence that goes on. " * 200
    assert all(len(p) <= MAX_CHARS for p in split(long))


def test_hash_embedder_is_deterministic_unit_and_meaningful() -> None:
    e = HashEmbedder()
    a, b, c = e.embed(["integration by parts", "use integration by parts here", "Cramer's rule"])
    assert len(a) == DIMENSIONS and math.isclose(sum(x * x for x in a), 1.0)
    assert e.embed(["integration by parts"])[0] == a

    def cos(u: list[float], v: list[float]) -> float:
        return sum(x * y for x, y in zip(u, v, strict=True))

    assert cos(a, b) > cos(a, c)


def test_versions_and_pins() -> None:
    e = HashEmbedder()
    assert corpus_version(True, e) == corpus_version(True, e) != corpus_version(False, e)
    assert "a1d4e43b" in pins() and "0109dfa6" in pins()
    numbers = [m.number for m in OPENSTAX]
    assert len(numbers) == len(set((m.volume, m.number) for m in OPENSTAX))
    assert "4.8" in numbers and all(f.url.startswith("https://gitlab.com/") for f in HEFFERON)

"""Which parts of which books, pinned to exact commits, and how to fetch them.

Only the chapters the solver covers are read: limits, derivatives, integrals, series
(for Taylor-series limits) and double integrals; linear systems, matrix inverses,
determinants and eigenvalues. Changing anything here gives a new corpus version, which
the next deploy loads (``ingest.corpus_version``).
"""

from __future__ import annotations

import hashlib
import logging
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("stepsolve.rag")

OPENSTAX_REPO = "openstax/osbooks-calculus-bundle"
OPENSTAX_COMMIT = "a1d4e43b56e53f7022f9eb04f727ee3b7d2c3ea3"
OPENSTAX_LICENSE = "CC BY-NC-SA 4.0"
HEFFERON_PROJECT = "jim.hefferon/linear-algebra"
HEFFERON_COMMIT = "0109dfa629247fdccb71dc5b58625171b3f014ba"
HEFFERON_LICENSE = "CC BY-SA 2.5"
HEFFERON_BOOK = "Hefferon, Linear Algebra"


@dataclass(frozen=True)
class OpenStaxModule:
    volume: int
    number: str  # "4.8": chapter.section, as the book numbers it
    module: str  # "m53619"
    chapter: str = ""  # the chapter's name

    @property
    def book(self) -> str:
        return f"OpenStax Calculus Volume {self.volume}"

    @property
    def slug(self) -> str:
        return f"calculus-volume-{self.volume}"

    @property
    def url(self) -> str:
        return (
            f"https://raw.githubusercontent.com/{OPENSTAX_REPO}/{OPENSTAX_COMMIT}"
            f"/modules/{self.module}/index.cnxml"
        )


@dataclass(frozen=True)
class HefferonFile:
    path: str  # "src/det/det3.tex"
    chapter: str  # "Four"
    section: int  # 3 for Four.III; 0 for a Topic
    about: str = ""  # the chapter's name

    @property
    def url(self) -> str:
        project = urllib.parse.quote(HEFFERON_PROJECT, safe="")
        path = urllib.parse.quote(self.path, safe="")
        return (
            f"https://gitlab.com/api/v4/projects/{project}/repository/files/{path}/raw"
            f"?ref={HEFFERON_COMMIT}"
        )


def _chapter(volume: int, chapter: int, name: str, modules: str) -> list[OpenStaxModule]:
    return [
        OpenStaxModule(volume, f"{chapter}.{k}", m, name)
        for k, m in enumerate(modules.split(), start=1)
    ]


# Module ids in book order, from the collection files at OPENSTAX_COMMIT (the
# introduction module of each chapter is left out).
OPENSTAX: tuple[OpenStaxModule, ...] = (
    *_chapter(1, 2, "Limits", "m53485 m53491 m53492 m53489 m53493"),
    *_chapter(
        1, 3, "Derivatives", "m53495 m53573 m53575 m53576 m53578 m53581 m53584 m53585 m53586"
    ),
    OpenStaxModule(1, "4.6", "m53596", "Applications of Derivatives: limits"),
    OpenStaxModule(1, "4.8", "m53619", "Applications of Derivatives: limits"),
    *_chapter(1, 5, "Integration", "m53624 m53631 m53632 m53633 m53634 m53635 m53636"),
    *_chapter(
        2, 3, "Techniques of Integration", "m53656 m53657 m53659 m53681 m53684 m53685 m53686"
    ),
    *_chapter(2, 6, "Power Series", "m53761 m53762 m53817 m53769"),
    *_chapter(3, 5, "Multiple Integration: double integrals", "m53949 m53963 m53966"),
)

HEFFERON: tuple[HefferonFile, ...] = (
    HefferonFile("src/gr/gr1.tex", "One", 1, "Linear Systems"),
    HefferonFile("src/gr/gr3.tex", "One", 3, "Linear Systems"),
    HefferonFile("src/map/map4.tex", "Three", 4, "Matrix Operations"),
    HefferonFile("src/det/det1.tex", "Four", 1, "Determinants"),
    HefferonFile("src/det/det3.tex", "Four", 3, "Determinants"),
    HefferonFile("src/det/cramer.tex", "Four", 0, "Determinants"),
    HefferonFile("src/jc/jc2.tex", "Five", 2, "Similarity: eigenvalues"),
)


def pins() -> str:
    """Everything that decides which text is read."""
    parts = [OPENSTAX_COMMIT, HEFFERON_COMMIT]
    parts += [f"{m.volume}:{m.number}:{m.module}:{m.chapter}" for m in OPENSTAX]
    parts += [f"{f.path}:{f.chapter}:{f.section}:{f.about}" for f in HEFFERON]
    return "|".join(parts)


def fetch(url: str, cache_dir: Path, attempts: int = 4) -> str:
    """The text at ``url``, from ``cache_dir`` when fetched before. The URLs name exact
    commits, so a cached copy never goes stale."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / hashlib.sha256(url.encode()).hexdigest()[:32]
    if path.exists():
        return path.read_text(encoding="utf-8")
    req = urllib.request.Request(url, headers={"User-Agent": "stepsolve-corpus/1"})  # noqa: S310
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed https URLs
                text: str = resp.read().decode("utf-8")
            break
        except OSError as exc:
            if attempt == attempts - 1:
                raise
            log.info("fetch failed (%s), retrying: %s", exc, url)
            time.sleep(2**attempt)
    path.write_text(text, encoding="utf-8")
    return text

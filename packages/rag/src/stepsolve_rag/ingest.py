"""Build the corpus and load it into Postgres, once per version.

    python -m stepsolve_rag.ingest            # the full books (downloads ~6 MB, once)
    python -m stepsolve_rag.ingest --sample   # two bundled files, offline

The version is a hash of the pinned sources, this package's code and the embedder, so
the AI service can call ``ensure_loaded`` on every start: it does the work only when
something changed (a deploy that touches none of it skips it in one query).
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from stepsolve_jobs.db import Database
from stepsolve_rag import hefferon, openstax, sources
from stepsolve_rag.embed import Embedder
from stepsolve_rag.embed import from_env as embedder_from_env
from stepsolve_rag.passages import Passage
from stepsolve_rag.store import Corpus

log = logging.getLogger("stepsolve.rag")

PACKAGE = Path(__file__).parent
SAMPLE = PACKAGE / "sample"
BATCH = 64


@dataclass(frozen=True)
class Loaded:
    version: str
    passages: int
    built: bool  # False when that version was already loaded
    seconds: float


def full_corpus(fetch: Callable[[str], str]) -> list[Passage]:
    out: list[Passage] = []
    for m in sources.OPENSTAX:
        out += openstax.module_passages(
            fetch(m.url), m.book, m.slug, m.number, sources.OPENSTAX_LICENSE, m.chapter
        )
    for f in sources.HEFFERON:
        out += hefferon.file_passages(
            fetch(f.url),
            f.chapter,
            f.section,
            sources.HEFFERON_BOOK,
            sources.HEFFERON_LICENSE,
            f.about,
        )
    return _unique(out)


def sample_corpus() -> list[Passage]:
    calc = (SAMPLE / "openstax-m53656.cnxml").read_text(encoding="utf-8")
    cramer = (SAMPLE / "hefferon-cramer.tex").read_text(encoding="utf-8")
    return _unique(
        openstax.module_passages(
            calc,
            "OpenStax Calculus Volume 2",
            "calculus-volume-2",
            "3.1",
            sources.OPENSTAX_LICENSE,
            "Techniques of Integration",
        )
        + hefferon.file_passages(
            cramer, "Four", 0, sources.HEFFERON_BOOK, sources.HEFFERON_LICENSE, "Determinants"
        )
    )


def _unique(passages: list[Passage]) -> list[Passage]:
    seen: set[str] = set()
    out = []
    for p in passages:
        if p.id not in seen:
            seen.add(p.id)
            out.append(p)
    return out


def corpus_version(sample: bool, embedder: Embedder) -> str:
    h = hashlib.sha256(f"{'sample' if sample else sources.pins()}|{embedder.name}".encode())
    for path in sorted(PACKAGE.rglob("*")):
        if path.is_file() and path.suffix in (".py", ".cnxml", ".tex"):
            h.update(path.relative_to(PACKAGE).as_posix().encode() + b"\0" + path.read_bytes())
    return h.hexdigest()[:16]


def ensure_loaded(
    db: Database,
    embedder: Embedder,
    sample: bool = False,
    cache_dir: Path | None = None,
) -> Loaded:
    t0 = time.perf_counter()
    corpus = Corpus(db)
    version = corpus_version(sample, embedder)
    if corpus.version() == version:
        rows = db.run("SELECT chunks FROM corpus_versions WHERE version = %s", (version,))
        return Loaded(version, int(rows[0][0]) if rows else 0, False, time.perf_counter() - t0)
    cache = cache_dir or Path(os.environ.get("CORPUS_CACHE", "/tmp/stepsolve-corpus"))  # noqa: S108
    passages = sample_corpus() if sample else full_corpus(lambda u: sources.fetch(u, cache))
    log.info("corpus %s: %d passages; embedding with %s", version, len(passages), embedder.name)
    vectors: list[list[float]] = []
    for i in range(0, len(passages), BATCH):
        vectors += embedder.embed([embed_text(p) for p in passages[i : i + BATCH]])
    corpus.load(version, passages, vectors)
    return Loaded(version, len(passages), True, time.perf_counter() - t0)


def embed_text(p: Passage) -> str:
    """What is embedded: where the passage is, then the passage."""
    return f"{p.section}. {p.title}.\n{p.body}"


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sample", action="store_true", help="the two bundled files, offline")
    ap.add_argument("--list", action="store_true", help="print passages, load nothing")
    args = ap.parse_args(argv)
    if args.list:
        cache = Path(os.environ.get("CORPUS_CACHE", "/tmp/stepsolve-corpus"))  # noqa: S108
        passages = (
            sample_corpus() if args.sample else full_corpus(lambda u: sources.fetch(u, cache))
        )
        for p in passages:
            print(f"{p.role:7} {p.section} | {p.title} | {','.join(p.techniques)}")
        print(f"{len(passages)} passages", file=sys.stderr)
        return 0
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    db = Database(url)
    db.migrate()
    loaded = ensure_loaded(db, embedder_from_env(), sample=args.sample)
    state = "built" if loaded.built else "already loaded"
    print(f"corpus {loaded.version}: {loaded.passages} passages, {state} in {loaded.seconds:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

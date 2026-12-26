"""Loading and searching the corpus in Postgres with pgvector. Runs when
TEST_DATABASE_URL is set (``make queue-test`` sets it to the Compose Postgres)."""

from __future__ import annotations

import os

import pytest

from stepsolve_jobs.db import Database
from stepsolve_rag.embed import HashEmbedder
from stepsolve_rag.ingest import embed_text, ensure_loaded
from stepsolve_rag.store import Corpus, citation_for

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture
def db() -> Database:
    assert URL
    d = Database(URL)
    d.migrate()
    return d


def test_load_once_then_search_and_cite(db: Database) -> None:
    e = HashEmbedder()
    first = ensure_loaded(db, e, sample=True)
    again = ensure_loaded(db, e, sample=True)
    assert first.passages == again.passages > 10
    assert not again.built and again.version == first.version

    corpus = Corpus(db)
    (q,) = e.embed([r"\int x e^x dx integration by parts"])
    hits = corpus.search(q, "indefinite_integral", k=4)
    assert len(hits) == 4
    assert all("by_parts" in h.passage.techniques for h in hits)
    assert hits[0].passage.role == "example"  # worked examples first
    assert corpus.search(q, "eigenvalues") == []  # nothing in the sample is about that

    table = corpus.citations()
    assert table["by_parts"]["section"] == "3.1 Integration by Parts"
    assert table["cramer"]["book"] == "Hefferon, Linear Algebra"
    assert citation_for("by_parts", table) == table["by_parts"]
    assert citation_for("u_substitution_2", {"u_substitution": {"x": "y"}}) == {"x": "y"}
    assert citation_for("isolate", table) is None


def test_a_new_version_replaces_the_old(db: Database) -> None:
    e = HashEmbedder()
    ensure_loaded(db, e, sample=True)
    corpus = Corpus(db)
    rows = db.run("SELECT id, body, book, section, title, role FROM corpus_chunks LIMIT 1")
    assert rows
    from stepsolve_rag.passages import Passage  # noqa: PLC0415

    p = Passage("Book", "1.1 S", "T", "text", "x" * 200, "https://example.org", "L", ("limit",))
    corpus.load("other-version", [p], e.embed([embed_text(p)]))
    assert corpus.version() == "other-version"
    assert db.run("SELECT count(*) FROM corpus_chunks")[0][0] == 1
    # The real version comes back on the next ensure_loaded.
    assert ensure_loaded(db, e, sample=True).built

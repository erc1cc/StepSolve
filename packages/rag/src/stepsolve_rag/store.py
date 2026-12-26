"""The corpus in Postgres (pgvector): loading a version, searching it, citing from it.

Search is filtered first and ranked second: only passages tagged with the problem's
kind take part, ordered by cosine distance to the problem's vector (an HNSW index), with
worked examples preferred. Only one corpus version is live; loading a new one replaces
the old in one transaction.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from stepsolve_jobs.db import Database
from stepsolve_rag.passages import Passage

ROLE_ORDER = {"example": 0, "rule": 1, "text": 2}


@dataclass(frozen=True)
class Hit:
    passage: Passage
    distance: float


def vector_literal(v: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


class Corpus:
    def __init__(self, db: Database) -> None:
        self.db = db

    def version(self) -> str | None:
        rows = self.db.run("SELECT version FROM corpus_versions ORDER BY loaded_at DESC LIMIT 1")
        return str(rows[0][0]) if rows else None

    def load(
        self, version: str, passages: Sequence[Passage], vectors: Sequence[Sequence[float]]
    ) -> None:
        """Replace whatever corpus is loaded with this one, atomically."""
        assert len(passages) == len(vectors)
        rows = [
            (
                p.id,
                version,
                p.book,
                p.section,
                p.title,
                p.role,
                list(p.topics),
                list(p.techniques),
                p.url,
                p.license,
                p.body,
                vector_literal(v),
            )
            for p, v in zip(passages, vectors, strict=True)
        ]
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM corpus_versions")
            conn.execute(
                "INSERT INTO corpus_versions (version, chunks) VALUES (%s, %s)",
                (version, len(rows)),
            )
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO corpus_chunks (id, version, book, section, title, role, topics,"
                    " techniques, url, license, body, embedding)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)"
                    " ON CONFLICT (id) DO NOTHING",
                    rows,
                )

    def search(self, vector: Sequence[float], kind: str, k: int = 4) -> list[Hit]:
        """The ``k`` passages about ``kind`` closest to ``vector``, examples first among
        near-equals (the closest 3k are re-ranked by role, then distance)."""
        rows = self.db.run(
            "SELECT book, section, title, role, body, url, license, topics, techniques,"
            " embedding <=> %s::vector AS distance FROM corpus_chunks"
            " WHERE %s = ANY(topics) ORDER BY distance LIMIT %s",
            (vector_literal(vector), kind, 3 * k),
        )
        hits = [Hit(_passage(r), float(r[9])) for r in rows]
        best = sorted(hits, key=lambda h: h.distance)[: 2 * k]
        return sorted(best, key=lambda h: (ROLE_ORDER.get(h.passage.role, 3), h.distance))[:k]

    def citations(self) -> dict[str, dict[str, str]]:
        """For each solver method id, the passage to cite: its rule if the book states
        one, else its first worked example, else its first explanation."""
        rows = self.db.run(
            "SELECT book, section, title, role, body, url, license, topics, techniques"
            " FROM corpus_chunks WHERE cardinality(techniques) > 0 ORDER BY book, section, id"
        )
        best: dict[str, tuple[int, Passage]] = {}
        for r in rows:
            p = _passage(r)
            rank = {"rule": 0, "example": 1}.get(p.role, 2)
            for t in p.techniques:
                if t not in best or rank < best[t][0]:
                    best[t] = (rank, p)
        return {t: p.citation() for t, (_, p) in best.items()}


def _passage(r: Sequence[Any]) -> Passage:
    return Passage(
        book=r[0],
        section=r[1],
        title=r[2],
        role=r[3],
        body=r[4],
        url=r[5],
        license=r[6],
        topics=tuple(r[7]),
        techniques=tuple(r[8]),
    )


def citation_for(method_id: str, table: dict[str, dict[str, str]]) -> dict[str, str] | None:
    """``u_substitution_2`` cites what ``u_substitution`` does."""
    return table.get(method_id) or table.get(re.sub(r"_\d+$", "", method_id))

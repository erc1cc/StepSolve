"""Postgres: the permanent record of verified solutions, and its schema migrations.

One connection per process, opened lazily and reopened after an error. That is enough
here (a few writes per solve, reads only on a Redis miss), and it uses no threads, which
matters in the worker: its supervisor forks sandboxed processes.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger("stepsolve.db")

# Applied in order, once each; the number of rows in schema_migrations is the version.
# Never edit one that has shipped: add a new one.
MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE solutions (
        key          text PRIMARY KEY,         -- solution_key: problem as written + solver
        problem_hash text NOT NULL,            -- canonical hash, variables renamed
        solver       text NOT NULL,            -- solver fingerprint that produced it
        kind         text NOT NULL,
        latex        text NOT NULL,            -- the input that was first solved
        body         jsonb NOT NULL,           -- the solution as the API returns it
        worker_ms    real NOT NULL,
        created_at   timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX solutions_problem_hash ON solutions (problem_hash);
    """,
    # Phase 7: the textbook corpus (RAG), proposed methods, and model spending.
    """
    CREATE EXTENSION IF NOT EXISTS vector;
    CREATE TABLE corpus_versions (
        version    text PRIMARY KEY,           -- hash of the sources, parsers and embedder
        chunks     int NOT NULL,
        loaded_at  timestamptz NOT NULL DEFAULT now()
    );
    CREATE TABLE corpus_chunks (
        id         text PRIMARY KEY,           -- hash of the book, place and text
        version    text NOT NULL REFERENCES corpus_versions ON DELETE CASCADE,
        book       text NOT NULL,              -- e.g. "OpenStax Calculus Volume 2"
        section    text NOT NULL,              -- e.g. "3.1 Integration by Parts"
        title      text NOT NULL,              -- example title, or the section's
        role       text NOT NULL,              -- example | rule | text
        topics     text[] NOT NULL,            -- problem kinds it is about
        techniques text[] NOT NULL,            -- method ids it teaches
        url        text NOT NULL,
        license    text NOT NULL,
        body       text NOT NULL,              -- plain text, math as $LaTeX$
        embedding  vector(512) NOT NULL
    );
    CREATE INDEX corpus_chunks_embedding ON corpus_chunks
        USING hnsw (embedding vector_cosine_ops);
    CREATE INDEX corpus_chunks_topics ON corpus_chunks USING gin (topics);
    CREATE TABLE ai_proposals (
        problem_key text NOT NULL,             -- stepsolve_core.jobs.problem_key
        prompt      text NOT NULL,             -- prompt version: a new prompt asks again
        model       text NOT NULL,
        proposal    jsonb NOT NULL,            -- as the model wrote it, unchecked
        sources     jsonb NOT NULL,            -- the passages it was shown
        created_at  timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (problem_key, prompt)
    );
    CREATE TABLE llm_spend (
        month         text PRIMARY KEY,        -- "2027-01", UTC
        usd           numeric(12, 6) NOT NULL DEFAULT 0,
        calls         int NOT NULL DEFAULT 0,
        input_tokens  bigint NOT NULL DEFAULT 0,
        output_tokens bigint NOT NULL DEFAULT 0
    );
    """,
    # Phase 8: seconds of speech transcribed each month.
    """
    CREATE TABLE voice_usage (
        month      text PRIMARY KEY,           -- "2027-01", UTC
        seconds    real NOT NULL DEFAULT 0,
        recordings int NOT NULL DEFAULT 0
    );
    """,
    # Phase 9: usage events (stepsolve_jobs.events) and the nightly job's daily totals.
    """
    CREATE TABLE events (
        id    uuid PRIMARY KEY,
        at    timestamptz NOT NULL,
        name  text NOT NULL,                   -- solve | read | job | ai_check | ask | walk
        visit uuid,                            -- random, forgotten when the page closes
        data  jsonb NOT NULL
    );
    CREATE INDEX events_at ON events (at);
    CREATE TABLE analytics_days (              -- days archived to S3 and totalled, UTC
        day         date PRIMARY KEY,
        events      int NOT NULL,
        archived_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE TABLE daily_stats (
        day    date NOT NULL REFERENCES analytics_days ON DELETE CASCADE,
        metric text NOT NULL,                  -- e.g. "ask_kind" (stepsolve_analytics.rollup)
        label  text NOT NULL DEFAULT '',       -- e.g. "derivative"
        value  double precision NOT NULL,
        PRIMARY KEY (day, metric, label)
    );
    """,
)
MIGRATION_LOCK = 5_210_001  # pg_advisory_lock id: one migrator at a time


class Database:
    def __init__(self, url: str, connect_timeout: int = 2) -> None:
        self.url = url
        self.connect_timeout = connect_timeout
        self._conn: psycopg.Connection[Any] | None = None
        self._lock = threading.Lock()

    def _connection(self) -> psycopg.Connection[Any]:
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(
                self.url, connect_timeout=self.connect_timeout, autocommit=True
            )
        return self._conn

    def run(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        """One statement, autocommitted; its rows if it returns any."""
        return self._run(sql, params)

    def _run(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with self._lock:
            try:
                cur = self._connection().execute(sql, params)
                return cur.fetchall() if cur.description else []
            except psycopg.Error:
                if self._conn is not None:
                    self._conn.close()
                self._conn = None
                raise

    @contextmanager
    def transaction(self) -> Iterator[psycopg.Connection[Any]]:
        """Several statements that succeed or fail together."""
        with self._lock:
            conn = self._connection()
            try:
                with conn.transaction():
                    yield conn
            except psycopg.Error:
                conn.close()
                self._conn = None
                raise

    def migrate(self) -> int:
        """Bring the schema up to date. Returns the number of migrations applied."""
        with self._lock, psycopg.connect(self.url, connect_timeout=self.connect_timeout) as conn:
            conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK,))
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    " version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
                )
                conn.commit()
                row = conn.execute("SELECT count(*) FROM schema_migrations").fetchone()
                done = int(row[0]) if row else 0
                for version, sql in enumerate(MIGRATIONS[done:], start=done + 1):
                    with conn.transaction():
                        conn.execute(sql)
                        conn.execute(
                            "INSERT INTO schema_migrations (version) VALUES (%s)", (version,)
                        )
                    log.info("applied migration %d", version)
                return len(MIGRATIONS) - done
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK,))
                conn.commit()

    def save_solution(
        self,
        key: str,
        problem_hash: str,
        solver: str,
        latex: str,
        body: dict[str, Any],
        worker_ms: float,
    ) -> None:
        self._run(
            "INSERT INTO solutions (key, problem_hash, solver, kind, latex, body, worker_ms)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (key) DO NOTHING",
            (key, problem_hash, solver, str(body.get("kind", "")), latex, Jsonb(body), worker_ms),
        )

    def load_solution(self, key: str) -> tuple[dict[str, Any], float] | None:
        rows = self._run("SELECT body, worker_ms FROM solutions WHERE key = %s", (key,))
        if not rows:
            return None
        body, ms = rows[0]
        return dict(body), float(ms)

    def update_solution(self, key: str, body: dict[str, Any]) -> None:
        self._run("UPDATE solutions SET body = %s WHERE key = %s", (Jsonb(body), key))

    def ping(self) -> None:
        self._run("SELECT 1")

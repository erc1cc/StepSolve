"""Postgres: the permanent record of verified solutions, and its schema migrations.

One connection per process, opened lazily and reopened after an error. That is enough
here (a few writes per solve, reads only on a Redis miss), and it uses no threads, which
matters in the worker: its supervisor forks sandboxed processes.
"""

from __future__ import annotations

import logging
import threading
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

    def ping(self) -> None:
        self._run("SELECT 1")

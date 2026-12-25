"""Postgres: migrations and the solutions table. Needs a real Postgres, so it runs when
TEST_DATABASE_URL is set (``make queue-test`` sets it to the Compose one)."""

from __future__ import annotations

import os
import uuid

import psycopg
import pytest

from stepsolve_jobs.db import MIGRATIONS, Database

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture
def db() -> Database:
    assert URL
    return Database(URL)


def test_migrations_apply_once(db: Database) -> None:
    db.migrate()
    assert db.migrate() == 0  # already up to date
    assert URL
    with psycopg.connect(URL) as conn:
        row = conn.execute("SELECT count(*) FROM schema_migrations").fetchone()
    assert row is not None and row[0] == len(MIGRATIONS)


def test_save_then_load_and_first_write_wins(db: Database) -> None:
    db.migrate()
    key = uuid.uuid4().hex * 2
    db.save_solution(key, "h", "s", "x+1", {"kind": "expression", "answer": "x+1"}, 4.5)
    db.save_solution(key, "h", "s", "1+x", {"kind": "expression", "answer": "other"}, 9.0)
    assert db.load_solution(key) == ({"kind": "expression", "answer": "x+1"}, 4.5)
    assert db.load_solution(uuid.uuid4().hex * 2) is None
    db.ping()

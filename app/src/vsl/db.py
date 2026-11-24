"""PostgreSQL への接続とマイグレーション。"""

from __future__ import annotations

import logging
from importlib import resources

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from vsl.config import get_settings

log = logging.getLogger(__name__)

# どのサービスが先に起動しても、マイグレーションが同時に走らないようにする
_MIGRATION_LOCK = 724_001


def connect() -> psycopg.Connection:
    return psycopg.connect(get_settings().database_url, row_factory=dict_row, autocommit=True)


def make_pool(min_size: int = 1, max_size: int = 8) -> ConnectionPool:
    return ConnectionPool(
        get_settings().database_url,
        min_size=min_size,
        max_size=max_size,
        kwargs={"row_factory": dict_row, "autocommit": True},
        open=True,
    )


def migrate(conn: psycopg.Connection) -> None:
    """`migrations/` の SQL を番号順に、まだ適用していないものだけ実行する。"""
    files = sorted(
        (f for f in resources.files("vsl.migrations").iterdir() if f.name.endswith(".sql")),
        key=lambda f: f.name,
    )
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations").fetchall()}
        for f in files:
            if f.name in done:
                continue
            log.info("マイグレーションを適用します: %s", f.name)
            conn.execute(f.read_text())
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (f.name,))

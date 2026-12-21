from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector
from psycopg_pool import ConnectionPool

from spotme.config import get_settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def _configure(conn: psycopg.Connection) -> None:
    try:
        register_vector(conn)
    except psycopg.ProgrammingError:
        # vector extension not installed yet (before first migrate)
        conn.rollback()
    else:
        conn.commit()


def get_pool() -> ConnectionPool:
    """Open a pool (min 1, max 10) against DATABASE_URL."""
    return ConnectionPool(
        get_settings().database_url,
        min_size=1,
        max_size=10,
        configure=_configure,
        open=True,
    )


def migrate(conn: psycopg.Connection) -> None:
    """Apply migrations/*.sql in filename order; idempotent."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    applied = {r[0] for r in conn.execute("SELECT name FROM schema_migrations").fetchall()}
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name in applied:
            continue
        conn.execute(path.read_text())
        conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
    conn.commit()

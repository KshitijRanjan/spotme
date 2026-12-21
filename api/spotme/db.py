from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector
from psycopg_pool import ConnectionPool

from spotme.config import get_settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

# Advisory lock key serialising migrate() across processes (several Cloud Run instances /
# CLI runs starting at once). Arbitrary constant, unique to this app.
MIGRATE_LOCK_KEY = 0x5F07_3E01
# hnsw.iterative_scan (spotme/search.py) needs pgvector >= 0.8; older servers silently
# return too few rows for small events.
MIN_PGVECTOR = (0, 8)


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


def server_pgvector_version(conn: psycopg.Connection) -> str | None:
    """Installed `vector` extension version, or None if the extension is not installed."""
    row = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
    return row[0] if row else None


def check_pgvector_version(version: str | None) -> None:
    """Raise RuntimeError unless `version` is >= MIN_PGVECTOR."""
    need = ".".join(map(str, MIN_PGVECTOR))
    try:
        parts = tuple(int(p) for p in (version or "").split(".")[:2])
    except ValueError:
        parts = ()
    if len(parts) < 2 or parts < MIN_PGVECTOR:
        raise RuntimeError(
            f"pgvector {version} < {need}: hnsw.iterative_scan unsupported; "
            f"upgrade the vector extension (ALTER EXTENSION vector UPDATE)"
        )


def check_pgvector(conn: psycopg.Connection) -> None:
    check_pgvector_version(server_pgvector_version(conn))


def migrate(conn: psycopg.Connection) -> None:
    """Apply migrations/*.sql in filename order; idempotent; then assert pgvector >= 0.8.

    Everything runs in one transaction holding a transaction-scoped advisory lock, so
    concurrent callers (several cold-starting instances, CLI runs) apply migrations one at a
    time. Transaction-scoped rather than session-scoped so it is also safe through a
    transaction-mode pooler (Neon's -pooler endpoint / PgBouncer).
    """
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATE_LOCK_KEY,))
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
    check_pgvector(conn)
    conn.commit()

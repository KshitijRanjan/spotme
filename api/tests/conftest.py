import os
import uuid

import psycopg
import pytest

from spotme import db


@pytest.fixture
def conn():
    """Connection inside a fresh, migrated, per-test schema (dropped afterwards)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    schema = f"t_{uuid.uuid4().hex}"
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f'CREATE SCHEMA "{schema}"')
        # vector extension lives in public; keep it on the search path
        c.execute(f'SET search_path TO "{schema}", public')
        try:
            db.migrate(c)
            yield c
        finally:
            c.execute("RESET search_path")
            c.execute(f'DROP SCHEMA "{schema}" CASCADE')


@pytest.fixture
def pool(conn):
    """Connection pool bound to the same isolated schema as `conn`.

    Every pooled connection runs `SET search_path` to the per-test schema in `configure`
    (and registers the vector type), so code using `pool.connection()` sees the rows the
    test inserted through `conn` (autocommit, so already visible). The schema is dropped by
    the `conn` fixture afterwards; the pool is closed first.
    """
    from pgvector.psycopg import register_vector
    from psycopg_pool import ConnectionPool

    schema = conn.execute("SELECT current_schema()").fetchone()[0]

    def configure(c):
        c.execute(f'SET search_path TO "{schema}", public')
        register_vector(c)
        c.commit()

    p = ConnectionPool(
        os.environ["TEST_DATABASE_URL"], min_size=1, max_size=4, configure=configure, open=True
    )
    p.wait(timeout=10)
    try:
        yield p
    finally:
        p.close()

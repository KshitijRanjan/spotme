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

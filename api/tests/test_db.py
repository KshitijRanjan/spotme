import psycopg
import pytest

from spotme import db


def _tables(conn):
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"
    ).fetchall()
    return {r[0] for r in rows}


def test_migrate_creates_tables_and_is_idempotent(conn):
    db.migrate(conn)
    db.migrate(conn)
    assert {"events", "photos", "faces"} <= _tables(conn)
    ext = conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()
    assert ext is not None


def test_unique_event_slug(conn):
    conn.execute("INSERT INTO events (slug, name) VALUES ('wedding', 'Wedding')")
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("INSERT INTO events (slug, name) VALUES ('wedding', 'Other')")


def test_unique_photo_key_per_event(conn):
    eid = conn.execute(
        "INSERT INTO events (slug, name) VALUES ('a', 'A') RETURNING id"
    ).fetchone()[0]
    conn.execute("INSERT INTO photos (event_id, key, thumb_key) VALUES (%s, 'k', 't')", (eid,))
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("INSERT INTO photos (event_id, key, thumb_key) VALUES (%s, 'k', 't2')", (eid,))


def test_indexes_exist(conn):
    rows = conn.execute(
        "SELECT indexdef FROM pg_indexes "
        "WHERE schemaname = current_schema() AND tablename = 'faces'"
    ).fetchall()
    defs = " ".join(r[0] for r in rows)
    assert "hnsw" in defs and "vector_cosine_ops" in defs
    assert "(event_id)" in defs

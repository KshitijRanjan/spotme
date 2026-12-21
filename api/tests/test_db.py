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


@pytest.mark.parametrize(
    ("version", "ok"),
    [
        ("0.7.4", False),
        ("0.5.1", False),
        ("0.8.0", True),
        ("0.8.7", True),
        ("0.10.1", True),
        ("1.0.0", True),
    ],
)
def test_check_pgvector_version(version, ok):
    if ok:
        db.check_pgvector_version(version)
    else:
        with pytest.raises(RuntimeError, match="pgvector"):
            db.check_pgvector_version(version)


def test_migrate_fails_loudly_on_old_server_pgvector(conn, monkeypatch):
    assert db.server_pgvector_version(conn)  # the real test server reports a version
    monkeypatch.setattr(db, "server_pgvector_version", lambda c: "0.7.0")
    with pytest.raises(RuntimeError, match="pgvector 0.7.0 < 0.8"):
        db.migrate(conn)


def test_migrate_waits_for_advisory_lock(conn):
    """A second instance migrating concurrently blocks until the first releases the lock."""
    import os
    import threading

    url = os.environ["TEST_DATABASE_URL"]
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    errors: list[BaseException] = []

    def run():
        try:
            with psycopg.connect(url) as c:
                c.execute(f'SET search_path TO "{schema}", public')
                c.commit()
                db.migrate(c)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    with psycopg.connect(url, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (db.MIGRATE_LOCK_KEY,))
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(1.0)
        assert t.is_alive(), "migrate did not wait for the advisory lock"
        holder.execute("SELECT pg_advisory_unlock(%s)", (db.MIGRATE_LOCK_KEY,))
    t.join(10)
    assert not t.is_alive() and not errors


def test_migrate_releases_advisory_lock(conn):
    db.migrate(conn)
    held = conn.execute(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
    ).fetchone()[0]
    assert held == 0

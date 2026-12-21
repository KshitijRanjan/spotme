import numpy as np
import pytest

from spotme import db, repo, search
from spotme.engine.base import EMBEDDING_DIM


def unit(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=EMBEDDING_DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def near(base: np.ndarray, seed: int, eps: float = 0.02) -> np.ndarray:
    v = base + eps * np.random.default_rng(seed).normal(size=EMBEDDING_DIM).astype(np.float32)
    return (v / np.linalg.norm(v)).astype(np.float32)


@pytest.fixture
def event(conn):
    return repo.create_event(conn, "ev", "Event")


def test_find_returns_matching_photos_only(conn, event):
    ids = [repo.add_photo(conn, event, f"k{i}", f"t{i}", [unit(i)]) for i in range(3)]
    res = search.find_photos(conn, event, unit(1), 0.9)
    assert [r.id for r in res] == [ids[1]]
    assert (res[0].key, res[0].thumb_key) == ("k1", "t1")


def test_photo_with_two_matching_faces_returned_once(conn, event):
    q = unit(5)
    pid = repo.add_photo(conn, event, "k", "t", [q, near(q, 1)])
    res = search.find_photos(conn, event, q, 0.9)
    assert [r.id for r in res] == [pid]


def test_results_sorted_and_limited_to_2000(conn, event):
    q = unit(7)
    for i in range(2010):
        repo.add_photo(conn, event, f"k{i}", f"t{i}", [q])
    res = search.find_photos(conn, event, q, 0.9)
    assert len(res) == 2000
    assert [r.id for r in res] == sorted(r.id for r in res)
    assert len(search.find_photos(conn, event, q, 0.9, limit=5)) == 5


def test_search_is_scoped_to_event(conn, event):
    other = repo.create_event(conn, "other", "Other")
    q = unit(9)
    a = repo.add_photo(conn, event, "a", "ta", [q])
    b = repo.add_photo(conn, other, "b", "tb", [q])
    assert [r.id for r in search.find_photos(conn, event, q, 0.9)] == [a]
    assert [r.id for r in search.find_photos(conn, other, q, 0.9)] == [b]


def test_no_matches_returns_empty_list(conn, event):
    repo.add_photo(conn, event, "k", "t", [unit(1)])
    assert search.find_photos(conn, event, unit(2), 0.9) == []
    assert search.find_photos(conn, repo.create_event(conn, "e2", "E2"), unit(1), 0.9) == []


def test_add_photo_twice_returns_none_second_time(conn, event):
    assert repo.add_photo(conn, event, "k", "t", [unit(1)]) is not None
    assert repo.add_photo(conn, event, "k", "t", [unit(1)]) is None
    n = conn.execute("SELECT count(*) FROM faces").fetchone()[0]
    assert n == 1


def test_photo_without_faces_is_stored(conn, event):
    assert repo.add_photo(conn, event, "k", "t", []) is not None
    assert conn.execute("SELECT count(*) FROM photos").fetchone()[0] == 1


def test_add_photo_is_atomic_on_bad_vector(conn, event):
    with pytest.raises(ValueError):
        repo.add_photo(conn, event, "k", "t", [unit(1), np.zeros(3, dtype=np.float32)])
    assert conn.execute("SELECT count(*) FROM photos").fetchone()[0] == 0


def test_small_event_found_despite_large_event_with_near_vectors(conn):
    """HNSW post-filters by event_id; iterative scan must still reach the small event."""
    # Force the planner onto the HNSW index (the production-scale plan) so the test is
    # meaningful on a tiny table; without iterative scan this returns nothing.
    conn.execute("DROP INDEX faces_event_id_idx")
    conn.execute("SET enable_seqscan = off")
    big = repo.create_event(conn, "big", "Big")
    small = repo.create_event(conn, "small", "Small")
    q = unit(42)
    # Small event first: in a tightly clustered synthetic graph late inserts can be
    # unreachable, which is an artefact of the data, not of the search under test.
    wanted = {
        repo.add_photo(conn, small, f"s{i}", f"ts{i}", [near(q, 10_000 + i, 0.016)])
        for i in range(3)
    }
    for i in range(600):
        repo.add_photo(conn, big, f"k{i}", f"t{i}", [near(q, i, 0.008)])
    res = search.find_photos(conn, small, q, 0.9)
    assert {r.id for r in res} == wanted


def test_delete_event_cascades(conn, event):
    repo.add_photo(conn, event, "k", "t", [unit(1)])
    repo.delete_event(conn, "ev")
    assert repo.get_event(conn, "ev") is None
    for t in ("photos", "faces"):
        assert conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0


def test_event_crud(conn):
    eid = repo.create_event(conn, "x", "X")
    ev = repo.get_event(conn, "x")
    assert ev.id == eid and ev.name == "X" and ev.created_at is not None
    assert [e.slug for e in repo.list_events(conn)] == ["x"]
    assert repo.get_event(conn, "nope") is None


def test_indexes_for_cascade_exist_and_migrate_idempotent(conn):
    db.migrate(conn)
    defs = " ".join(
        r[0]
        for r in conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema()"
        ).fetchall()
    )
    assert "faces USING btree (photo_id)" in defs
    assert "photos USING btree (event_id)" in defs


def test_works_on_connection_without_vector_adapter(conn):
    # conn fixture never calls register_vector: repo/search must not depend on it.
    eid = repo.create_event(conn, "na", "NA")
    pid = repo.add_photo(conn, eid, "k", "t", [unit(3)])
    assert [r.id for r in search.find_photos(conn, eid, unit(3), 0.9)] == [pid]


def test_pooled_connection_works_before_and_after_first_migrate(monkeypatch):
    """Pool connections may open before `vector` exists; repo/search must not care."""
    import os
    import uuid

    from spotme import db

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    monkeypatch.setenv("DATABASE_URL", url)
    pool = db.get_pool()
    slug = f"pool-{uuid.uuid4().hex}"
    try:
        with pool.connection() as c:
            db.migrate(c)
            eid = repo.create_event(c, slug, "Pool")
            pid = repo.add_photo(c, eid, "k", "t", [unit(4)])
            assert [r.id for r in search.find_photos(c, eid, unit(4), 0.9)] == [pid]
            repo.delete_event(c, slug)
    finally:
        pool.close()

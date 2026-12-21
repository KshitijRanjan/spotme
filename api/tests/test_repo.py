from spotme import repo
from spotme.engine import seeded_vector


def test_photo_exists_and_count(conn):
    event_id = repo.create_event(conn, "ev1", "Event 1")
    other = repo.create_event(conn, "ev2", "Event 2")
    assert repo.photo_exists(conn, event_id, "k1") is False
    assert repo.photo_count(conn, event_id) == 0
    repo.add_photo(conn, event_id, "k1", "t1", [seeded_vector(1)])
    repo.add_photo(conn, event_id, "k2", "t2", [])
    assert repo.photo_exists(conn, event_id, "k1") is True
    assert repo.photo_exists(conn, event_id, "k3") is False
    assert repo.photo_exists(conn, other, "k1") is False  # scoped to the event
    assert repo.photo_count(conn, event_id) == 2
    assert repo.photo_count(conn, other) == 0

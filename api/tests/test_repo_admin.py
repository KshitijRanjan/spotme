import threading
from datetime import UTC, datetime, timedelta

import pytest

from spotme import db, repo
from spotme.engine import seeded_vector

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def _cols(conn, table):
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s",
        (table,),
    ).fetchall()
    return {r[0] for r in rows}


def test_migration_003_applies_on_top_of_001_002_and_is_idempotent(conn):
    names = [r[0] for r in conn.execute("SELECT name FROM schema_migrations ORDER BY name")]
    assert names == ["001_init.sql", "002_indexes.sql", "003_admin_drive.sql"]
    assert {"drive_folder_id", "expires_at", "ended_at"} <= _cols(conn, "events")
    assert "source_id" in _cols(conn, "photos")
    assert {
        "id", "event_id", "state", "total", "done", "failed", "skipped",
        "error", "created_at", "started_at", "finished_at",
    } <= _cols(conn, "import_jobs")  # fmt: skip
    # run the SQL file again directly: every statement must be a no-op
    conn.execute((db.MIGRATIONS_DIR / "003_admin_drive.sql").read_text())
    db.migrate(conn)
    assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 3


def test_new_event_fields_default_to_none(conn):
    repo.create_event(conn, "ev", "Ev")
    ev = repo.get_event(conn, "ev")
    assert ev.drive_folder_id is None and ev.expires_at is None and ev.ended_at is None
    assert repo.list_events(conn)[0].expires_at is None


def test_set_event_admin_fields(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    repo.set_event_admin_fields(conn, eid, "folder123", NOW)
    ev = repo.get_event(conn, "ev")
    assert ev.drive_folder_id == "folder123" and ev.expires_at == NOW
    repo.set_event_admin_fields(conn, eid, None, None)
    ev = repo.get_event(conn, "ev")
    assert ev.drive_folder_id is None and ev.expires_at is None


def test_start_import_job_rejects_a_second_active_job(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    job = repo.latest_import_job(conn, eid)
    assert job.id == jid and job.state == "queued"
    assert (job.total, job.done, job.failed, job.skipped) == (0, 0, 0, 0)
    assert job.error is None and job.started_at is None and job.finished_at is None
    with pytest.raises(repo.ImportAlreadyRunning):
        repo.start_import_job(conn, eid)
    repo.update_import_job(conn, jid, state="running", started_at=datetime.now(UTC))
    with pytest.raises(repo.ImportAlreadyRunning):
        repo.start_import_job(conn, eid)
    repo.update_import_job(conn, jid, state="done", finished_at=NOW)
    assert repo.start_import_job(conn, eid) != jid  # finished jobs do not block


def test_active_job_is_per_event(conn):
    a = repo.create_event(conn, "a", "A")
    b = repo.create_event(conn, "b", "B")
    repo.start_import_job(conn, a)
    repo.start_import_job(conn, b)


def test_stale_running_job_is_reaped_and_a_new_one_can_start(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    old = repo.start_import_job(conn, eid)
    conn.execute(
        "UPDATE import_jobs SET state='running', started_at = now() - interval '7 hours' "
        "WHERE id = %s",
        (old,),
    )
    new = repo.start_import_job(conn, eid)
    assert new != old
    row = conn.execute(
        "SELECT state, error, finished_at FROM import_jobs WHERE id = %s", (old,)
    ).fetchone()
    assert row[0] == "failed" and row[1] == "Import timed out." and row[2] is not None


def test_stale_queued_job_is_reaped(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    old = repo.start_import_job(conn, eid)
    conn.execute(
        "UPDATE import_jobs SET created_at = now() - interval '7 hours' WHERE id = %s", (old,)
    )
    assert repo.start_import_job(conn, eid) != old
    assert conn.execute("SELECT state FROM import_jobs WHERE id = %s", (old,)).fetchone()[0] == (
        "failed"
    )


def test_fresh_running_job_is_not_reaped(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    conn.execute(
        "UPDATE import_jobs SET state='running', started_at = now() - interval '5 hours' "
        "WHERE id = %s",
        (jid,),
    )
    with pytest.raises(repo.ImportAlreadyRunning):
        repo.start_import_job(conn, eid)


def test_concurrent_start_import_job_only_one_wins(conn, pool):
    eid = repo.create_event(conn, "ev", "Ev")
    barrier = threading.Barrier(2)
    results: list[object] = []

    def run():
        with pool.connection() as c:
            barrier.wait(timeout=10)
            try:
                results.append(repo.start_import_job(c, eid))
            except repo.ImportAlreadyRunning as e:
                results.append(e)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert len(results) == 2
    assert sum(isinstance(r, repo.ImportAlreadyRunning) for r in results) == 1
    assert conn.execute("SELECT count(*) FROM import_jobs").fetchone()[0] == 1


def test_update_import_job_whitelist_and_state_validation(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    repo.update_import_job(
        conn, jid, state="running", total=10, done=3, failed=1, skipped=2, error="x",
        started_at=NOW,
    )  # fmt: skip
    job = repo.latest_import_job(conn, eid)
    assert (job.state, job.total, job.done, job.failed, job.skipped) == ("running", 10, 3, 1, 2)
    assert job.error == "x" and job.started_at == NOW
    with pytest.raises(ValueError):
        repo.update_import_job(conn, jid, event_id=eid)
    with pytest.raises(ValueError):
        repo.update_import_job(conn, jid, **{"state = 'done', total": 1})
    with pytest.raises(ValueError):
        repo.update_import_job(conn, jid, state="bogus")
    assert repo.latest_import_job(conn, eid).state == "running"  # untouched
    repo.update_import_job(conn, jid)  # no fields: no-op


def test_db_check_rejects_bad_state(conn):
    import psycopg

    eid = repo.create_event(conn, "ev", "Ev")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO import_jobs (event_id, state) VALUES (%s, 'weird')", (eid,))


def test_latest_import_job_none_and_ordering(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    assert repo.latest_import_job(conn, eid) is None
    first = repo.start_import_job(conn, eid)
    repo.update_import_job(conn, first, state="done", finished_at=NOW)
    conn.execute("UPDATE import_jobs SET created_at = now() - interval '1 hour'")
    second = repo.start_import_job(conn, eid)
    assert repo.latest_import_job(conn, eid).id == second


def test_extend_event_adds_days_from_max_expires_at_now(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    # no expiry yet: counts from now
    assert repo.extend_event(conn, "ev", 7, NOW) == NOW + timedelta(days=7)
    # future expiry: counts from expires_at
    assert repo.extend_event(conn, "ev", 3, NOW) == NOW + timedelta(days=10)
    assert repo.get_event(conn, "ev").expires_at == NOW + timedelta(days=10)
    # past expiry (not yet purged): counts from now
    repo.set_event_admin_fields(conn, eid, None, NOW - timedelta(days=5))
    assert repo.extend_event(conn, "ev", 2, NOW) == NOW + timedelta(days=2)


def test_extend_event_bounds_unknown_and_ended(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    for bad in (0, -1, 366):
        with pytest.raises(ValueError):
            repo.extend_event(conn, "ev", bad, NOW)
    repo.extend_event(conn, "ev", 1, NOW)
    repo.extend_event(conn, "ev", 365, NOW)
    with pytest.raises(LookupError):
        repo.extend_event(conn, "nope", 5, NOW)
    repo.mark_ended(conn, eid, NOW)
    with pytest.raises(repo.EventEnded):
        repo.extend_event(conn, "ev", 5, NOW)
    assert repo.get_event(conn, "ev").ended_at == NOW  # never un-ended


def test_expired_events_returns_only_unended_events_past_expiry(conn):
    past1 = repo.create_event(conn, "past1", "P1")
    past2 = repo.create_event(conn, "past2", "P2")
    future = repo.create_event(conn, "future", "F")
    none = repo.create_event(conn, "none", "N")  # noqa: F841
    ended = repo.create_event(conn, "ended", "E")
    repo.set_event_admin_fields(conn, past1, None, NOW - timedelta(days=1))
    repo.set_event_admin_fields(conn, past2, None, NOW - timedelta(days=2))
    repo.set_event_admin_fields(conn, future, None, NOW + timedelta(days=1))
    repo.set_event_admin_fields(conn, ended, None, NOW - timedelta(days=3))
    repo.mark_ended(conn, ended, NOW)
    assert [e.slug for e in repo.expired_events(conn, NOW)] == ["past2", "past1"]
    repo.set_event_admin_fields(conn, future, None, NOW)  # boundary: <= now
    assert "future" in [e.slug for e in repo.expired_events(conn, NOW)]


def test_mark_ended_is_idempotent(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    repo.mark_ended(conn, eid, NOW)
    repo.mark_ended(conn, eid, NOW + timedelta(days=1))
    assert repo.get_event(conn, "ev").ended_at == NOW


def test_add_photo_with_source_id_dedupes_on_re_add(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    assert repo.photo_exists_by_source(conn, eid, "drive1") is False
    first = repo.add_photo(conn, eid, "k1", "t1", [seeded_vector(1)], source_id="drive1")
    assert first is not None
    assert repo.photo_exists_by_source(conn, eid, "drive1") is True
    # same source id under a different key is a duplicate; no photo and no faces added
    assert repo.add_photo(conn, eid, "k2", "t2", [seeded_vector(2)], source_id="drive1") is None
    assert repo.photo_count(conn, eid) == 1
    assert conn.execute("SELECT count(*) FROM faces").fetchone()[0] == 1
    # scoped per event
    other = repo.create_event(conn, "ev2", "Ev2")
    assert repo.photo_exists_by_source(conn, other, "drive1") is False
    assert repo.add_photo(conn, other, "k1", "t1", [], source_id="drive1") is not None


def test_null_source_ids_do_not_collide(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    for i in range(3):
        assert repo.add_photo(conn, eid, f"k{i}", f"t{i}", []) is not None
    assert repo.photo_count(conn, eid) == 3
    assert repo.add_photo(conn, eid, "k0", "t0", []) is None  # key dedupe still works


def test_delete_event_cascades_import_jobs(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    repo.start_import_job(conn, eid)
    assert conn.execute("SELECT count(*) FROM import_jobs").fetchone()[0] == 1
    repo.delete_event(conn, "ev")
    assert conn.execute("SELECT count(*) FROM import_jobs").fetchone()[0] == 0


# -- admin helpers (Task 20) ---------------------------------------------------------------


def test_create_event_admin_sets_fields_in_one_transaction(conn):
    eid = repo.create_event_admin(conn, "adm", "Adm", "folder123", NOW + timedelta(days=30))
    ev = repo.get_event(conn, "adm")
    assert ev.id == eid and ev.drive_folder_id == "folder123"
    assert ev.expires_at == NOW + timedelta(days=30)


def test_create_event_admin_rolls_back_on_failure(conn, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(repo, "set_event_admin_fields", boom)
    with pytest.raises(RuntimeError):
        repo.create_event_admin(conn, "adm", "Adm", "f", NOW)
    assert repo.get_event(conn, "adm") is None


class _CountingConn:
    def __init__(self, conn):
        self._conn = conn
        self.executes = 0

    def execute(self, *a, **k):
        self.executes += 1
        return self._conn.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_list_admin_events_one_query_with_counts_and_latest_job(conn):
    a = repo.create_event(conn, "a", "A")
    repo.create_event(conn, "b", "B")
    repo.add_photo(conn, a, "k1", "t1", [seeded_vector(1)])
    repo.add_photo(conn, a, "k2", "t2", [])
    j1 = repo.start_import_job(conn, a)
    repo.update_import_job(conn, j1, state="done")
    j2 = repo.start_import_job(conn, a)
    counting = _CountingConn(conn)
    rows = repo.list_admin_events(counting)
    assert counting.executes == 2  # one stale-job reap + ONE select regardless of event count
    by = {r.event.slug: r for r in rows}
    assert by["a"].photo_count == 2 and by["a"].job.id == j2
    assert by["b"].photo_count == 0 and by["b"].job is None
    one = repo.list_admin_events(conn, slug="b")
    assert [r.event.slug for r in one] == ["b"]
    assert repo.list_admin_events(conn, slug="zzz") == []


def test_fail_active_import_jobs(conn):
    a = repo.create_event(conn, "a", "A")
    done = repo.start_import_job(conn, a)
    repo.update_import_job(conn, done, state="done")
    run = repo.start_import_job(conn, a)
    repo.update_import_job(conn, run, state="running")
    assert repo.fail_active_import_jobs(conn, a, "Event deleted.") == 1
    job = repo.latest_import_job(conn, a)
    assert job.state == "failed" and job.error == "Event deleted." and job.finished_at
    states = [r[0] for r in conn.execute("SELECT state FROM import_jobs ORDER BY created_at")]
    assert states == ["done", "failed"]


# -- stale job handling at read time ----------------------------------------------------------


def _job_state(conn, jid):
    return conn.execute("SELECT state, error FROM import_jobs WHERE id = %s", (jid,)).fetchone()


def _age(conn, jid, *, state="queued", created=None, started=None):
    conn.execute(
        "UPDATE import_jobs SET state = %s, "
        "created_at = now() - %s::interval, "
        "started_at = CASE WHEN %s::text IS NULL THEN NULL ELSE now() - %s::interval END "
        "WHERE id = %s",
        (state, created or "0 seconds", started, started, jid),
    )


def test_list_keeps_fresh_queued_job_queued(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    _age(conn, jid, created="14 minutes")
    [row] = repo.list_admin_events(conn)
    assert row.job.state == "queued" and row.job.error is None


def test_list_fails_queued_job_older_than_15_minutes_and_sync_is_allowed(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    _age(conn, jid, created="16 minutes")
    [row] = repo.list_admin_events(conn, slug="ev")
    assert (row.job.state, row.job.error) == ("failed", "Import timed out.")
    assert row.job.finished_at is not None
    assert repo.start_import_job(conn, eid) != jid


def test_list_fails_running_job_past_stale_interval(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    _age(conn, jid, state="running", created="7 hours", started="6 hours 5 minutes")
    [row] = repo.list_admin_events(conn)
    assert (row.job.state, row.job.error) == ("failed", "Import timed out.")


def test_list_keeps_recent_running_job_running_even_if_created_long_ago(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    _age(conn, jid, state="running", created="2 hours", started="1 hour")
    [row] = repo.list_admin_events(conn)
    assert row.job.state == "running"
    assert _job_state(conn, jid) == ("running", None)


def test_queued_job_between_15_minutes_and_6_hours_is_reaped_by_start_too(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    jid = repo.start_import_job(conn, eid)
    _age(conn, jid, created="30 minutes")
    assert repo.start_import_job(conn, eid) != jid


def test_add_photo_raises_event_ended_when_event_row_is_gone(conn):
    eid = repo.create_event(conn, "ev", "Ev")
    conn.execute("DELETE FROM events WHERE id = %s", (eid,))
    with pytest.raises(repo.EventEnded):
        repo.add_photo(conn, eid, "k", "t", [])

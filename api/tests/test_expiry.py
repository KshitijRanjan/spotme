"""Task 21: guest 410 after expiry, the purge job and `spotme purge-expired`."""

import io
import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from spotme import expiry, repo
from spotme.cli import main
from spotme.config import Settings
from spotme.engine import FaceEmbedding, FakeEngine, seeded_vector
from spotme.jobs import FakeJobRunner
from spotme.routes import create_app
from spotme.storage import InMemoryStorage

SECRET = "s3cret-admin-value-0123456789-abcdefghij"
AUTH = {"X-Admin-Secret": SECRET}
ORIGIN = "https://app.example.com"
FOLDER = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def make_settings(**kw) -> Settings:
    d = dict(
        database_url="",
        allowed_origins=[ORIGIN],
        rate_limit="100/minute",
        match_threshold=0.9,
        r2_endpoint_url="",
        r2_access_key_id="",
        r2_secret_access_key="",
        r2_bucket="",
        public_base_url="https://cdn.example.com/",
        admin_secret=SECRET,
    )
    d.update(kw)
    return Settings(**d)


def jpeg(size=(64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (120, 80, 60)).save(buf, "JPEG")
    return buf.getvalue()


def _event(conn, slug, *, expires_at=None, ended=False, folder=FOLDER):
    eid = repo.create_event(conn, slug, slug.title())
    repo.set_event_admin_fields(conn, eid, folder, expires_at)
    if ended:
        repo.mark_ended(conn, eid, NOW - timedelta(hours=1))
    return eid


def _photo(conn, eid, slug, name):
    return repo.add_photo(
        conn,
        eid,
        f"events/{slug}/orig/{name}",
        f"events/{slug}/thumb/{name}",
        [seeded_vector(1)],
    )


def _count(conn, table, eid):
    return conn.execute(f"SELECT count(*) FROM {table} WHERE event_id = %s", (eid,)).fetchone()[0]


def _put_event_objects(storage, slug):
    storage.put(f"events/{slug}/orig/a.jpg", b"a", "image/jpeg")
    storage.put(f"events/{slug}/thumb/a.jpg", b"t", "image/jpeg")


@pytest.fixture
def engine():
    return FakeEngine({(64, 48): [FaceEmbedding(seeded_vector(1), 100.0)]})


@pytest.fixture
def runner():
    return FakeJobRunner()


@pytest.fixture
def client(pool, engine, runner):
    app = create_app(make_settings(), engine, pool, storage=InMemoryStorage(), runner=runner)
    return TestClient(app)


def _find_me(client, slug, **kw):
    kw.setdefault("files", {"file": ("s.jpg", jpeg(), "image/jpeg")})
    return client.post(f"/events/{slug}/find-me", **kw)


PAST = datetime.now(UTC) - timedelta(seconds=1)


# -- the helper ------------------------------------------------------------------------------


def test_is_expired_helper():
    def ev(expires_at=None, ended_at=None):
        return repo.Event(
            id=None, slug="s", name="n", created_at=NOW, expires_at=expires_at, ended_at=ended_at
        )

    assert not expiry._is_expired(ev(), NOW)  # NULL expires_at: never expires
    assert not expiry._is_expired(ev(expires_at=NOW + timedelta(seconds=1)), NOW)
    assert expiry._is_expired(ev(expires_at=NOW), NOW)  # boundary: <= now
    assert expiry._is_expired(ev(expires_at=NOW - timedelta(days=1)), NOW)
    assert expiry._is_expired(ev(ended_at=NOW - timedelta(days=1)), NOW)
    assert expiry._is_expired(ev(expires_at=NOW + timedelta(days=9), ended_at=NOW), NOW)


def test_admin_uses_the_shared_helper():
    from spotme import admin

    assert admin._is_expired is expiry._is_expired


# -- guest 410 --------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["expired", "ended"])
def test_guest_event_endpoint_returns_410_after_expiry(conn, client, how):
    if how == "expired":
        _event(conn, "ev", expires_at=PAST)
    else:
        _event(conn, "ev", expires_at=datetime.now(UTC) + timedelta(days=5), ended=True)
    r = client.get("/events/ev", headers={"Origin": ORIGIN})
    assert r.status_code == 410
    assert r.json() == {"error": "expired"}
    assert r.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.parametrize("how", ["expired", "ended"])
def test_find_me_returns_410_for_expired_event(conn, client, engine, how):
    eid = _event(conn, "ev", expires_at=PAST if how == "expired" else None)
    _photo(conn, eid, "ev", "a.jpg")
    if how == "ended":
        repo.mark_ended(conn, eid, NOW)
    r = _find_me(client, "ev", headers={"Origin": ORIGIN})
    assert r.status_code == 410
    assert r.json() == {"error": "expired"}
    assert r.headers["access-control-allow-origin"] == ORIGIN
    assert engine.calls == 0  # no selfie processing


def test_find_me_410_before_reading_the_body(conn, client, engine):
    _event(conn, "ev", expires_at=PAST)
    # declared far over the limit and not multipart: reading it would give 400
    r = client.post(
        "/events/ev/find-me",
        content=b"not multipart at all",
        headers={"Content-Type": "text/plain", "Content-Length": str(50 * 1024 * 1024)},
    )
    assert (r.status_code, r.json()) == (410, {"error": "expired"})

    def body():
        raise AssertionError("body must not be read")
        yield b""  # pragma: no cover

    r = client.post(
        "/events/ev/find-me", content=body(), headers={"Content-Type": "multipart/form-data"}
    )
    assert (r.status_code, r.json()) == (410, {"error": "expired"})
    assert engine.calls == 0


def test_guest_event_returns_expires_at(conn, client):
    exp = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    _event(conn, "ev", expires_at=exp)
    _event(conn, "forever", expires_at=None)
    r = client.get("/events/ev")
    assert r.status_code == 200
    assert r.json() == {"slug": "ev", "name": "Ev", "expires_at": "2030-01-02T03:04:05Z"}
    r = client.get("/events/forever")
    assert r.json() == {"slug": "forever", "name": "Forever", "expires_at": None}


def test_unexpired_and_never_expiring_events_unaffected(conn, client):
    for slug, exp in (("soon", datetime.now(UTC) + timedelta(minutes=5)), ("forever", None)):
        eid = _event(conn, slug, expires_at=exp)
        pid = _photo(conn, eid, slug, "a.jpg")
        assert client.get(f"/events/{slug}").status_code == 200
        r = _find_me(client, slug)
        assert r.status_code == 200
        assert [p["id"] for p in r.json()["photos"]] == [str(pid)]


def test_unknown_event_still_404(client):
    assert client.get("/events/nope").status_code == 404
    assert _find_me(client, "nope").status_code == 404


def test_import_started_after_expiry_is_rejected(conn, client, runner):
    _event(conn, "old", expires_at=PAST)
    r = client.post("/admin/events/old/sync", headers=AUTH)
    assert (r.status_code, r.json()) == (410, {"error": "expired"})
    assert runner.calls == []


# -- purge ------------------------------------------------------------------------------------


class RecordingStorage(InMemoryStorage):
    def __init__(self, fail_for=()):
        super().__init__()
        self.fail_for = set(fail_for)
        self.calls: list[str] = []

    def delete_prefix(self, prefix):
        self.calls.append(prefix)
        if any(prefix == f"events/{s}/" for s in self.fail_for):
            raise RuntimeError(f"boom {prefix} key=AKIASECRET")
        super().delete_prefix(prefix)


def test_purge_deletes_objects_rows_and_marks_ended(conn, pool):
    eid = _event(conn, "old", expires_at=NOW - timedelta(days=1))
    _photo(conn, eid, "old", "a.jpg")
    _photo(conn, eid, "old", "b.jpg")
    keep = _event(conn, "keep", expires_at=NOW + timedelta(days=1))
    _photo(conn, keep, "keep", "a.jpg")
    storage = RecordingStorage()
    _put_event_objects(storage, "old")
    _put_event_objects(storage, "keep")

    assert expiry.purge_expired(pool, storage, now=NOW) == ["old"]

    assert sorted(storage.objects) == ["events/keep/orig/a.jpg", "events/keep/thumb/a.jpg"]
    assert storage.calls == ["events/old/", "events/old/"]  # delete, then the sweep
    assert _count(conn, "photos", eid) == 0
    assert _count(conn, "faces", eid) == 0
    ev = repo.get_event(conn, "old")
    assert ev is not None and ev.ended_at == NOW  # the row is kept so guests see "ended"
    assert _count(conn, "photos", keep) == 1 and _count(conn, "faces", keep) == 1
    assert repo.get_event(conn, "keep").ended_at is None


def test_purge_continues_past_one_failing_event_and_leaves_it_unended(conn, pool, caplog):
    bad = _event(conn, "bad", expires_at=NOW - timedelta(days=2))
    _photo(conn, bad, "bad", "a.jpg")
    good = _event(conn, "good", expires_at=NOW - timedelta(days=1))
    _photo(conn, good, "good", "a.jpg")
    storage = RecordingStorage(fail_for={"bad"})
    _put_event_objects(storage, "bad")
    _put_event_objects(storage, "good")

    with caplog.at_level(logging.INFO, logger="spotme"):
        report = expiry.purge_expired_report(pool, storage, now=NOW)
    assert report.purged == ["good"] and report.failed == ["bad"]

    assert repo.get_event(conn, "bad").ended_at is None
    assert _count(conn, "photos", bad) == 1  # rows untouched: next run retries
    assert repo.get_event(conn, "good").ended_at == NOW
    assert _count(conn, "photos", good) == 0
    assert not any(k.startswith("events/good/") for k in storage.objects)
    assert "RuntimeError" in caplog.text
    assert "AKIASECRET" not in caplog.text and "boom" not in caplog.text
    # next run (storage healthy again) finishes the job
    storage.fail_for.clear()
    assert expiry.purge_expired(pool, storage, now=NOW) == ["bad"]
    assert _count(conn, "photos", bad) == 0


def test_purge_fails_the_running_import_job(conn, pool):
    eid = _event(conn, "old", expires_at=NOW - timedelta(days=1))
    job = repo.start_import_job(conn, eid)
    repo.update_import_job(conn, job, state="running", started_at=NOW)
    other = _event(conn, "other", expires_at=NOW + timedelta(days=3))
    other_job = repo.start_import_job(conn, other)
    expiry.purge_expired(pool, InMemoryStorage(), now=NOW)
    j = repo.latest_import_job(conn, eid)
    assert j.state == "failed" and j.error == expiry.EVENT_EXPIRED and j.finished_at
    assert repo.latest_import_job(conn, other).id == other_job
    assert repo.latest_import_job(conn, other).state == "queued"


def test_purge_second_sweep_removes_object_uploaded_in_between(conn, pool):
    eid = _event(conn, "old", expires_at=NOW - timedelta(days=1))
    _photo(conn, eid, "old", "a.jpg")

    class LateUpload(InMemoryStorage):
        def __init__(self):
            super().__init__()
            self.n = 0

        def delete_prefix(self, prefix):
            super().delete_prefix(prefix)
            self.n += 1
            if self.n == 1:  # an in-flight importer upload lands right after the first pass
                self.put(f"{prefix}orig/late.jpg", b"x", "image/jpeg")

    storage = LateUpload()
    _put_event_objects(storage, "old")
    assert expiry.purge_expired(pool, storage, now=NOW) == ["old"]
    assert storage.n == 2
    assert storage.objects == {}


def test_failed_second_sweep_is_retried_next_run(conn, pool):
    _event(conn, "old", expires_at=NOW - timedelta(days=1))

    class SweepFails(InMemoryStorage):
        def __init__(self):
            super().__init__()
            self.n = 0

        def delete_prefix(self, prefix):
            self.n += 1
            if self.n == 1:  # a late upload lands after the first pass ...
                super().delete_prefix(prefix)
                self.put(f"{prefix}orig/late.jpg", b"x", "image/jpeg")
                return
            if self.n == 2:  # ... and the sweep that would remove it fails
                raise RuntimeError("sweep")
            super().delete_prefix(prefix)

    storage = SweepFails()
    report = expiry.purge_expired_report(pool, storage, now=NOW)
    assert report.purged == [] and report.failed == ["old"]
    assert repo.get_event(conn, "old").ended_at == NOW  # rows are gone, guests see "ended"
    assert list(storage.objects) == ["events/old/orig/late.jpg"]

    report = expiry.purge_expired_report(pool, storage, now=NOW + timedelta(days=1))
    assert report.failed == [] and report.purged == [] and report.reswept == ["old"]
    assert storage.objects == {}


def test_importer_cleanup_leftover_is_removed_next_run(conn, pool):
    """An object left under an ended event's prefix (e.g. failed importer cleanup)."""
    _event(conn, "gone", ended=True)  # ended an hour before NOW
    storage = InMemoryStorage()
    storage.put("events/gone/orig/x.jpg", b"x", "image/jpeg")
    storage.put("events/other/orig/x.jpg", b"x", "image/jpeg")
    report = expiry.purge_expired_report(pool, storage, now=NOW)
    assert report.reswept == ["gone"] and report.failed == []
    assert list(storage.objects) == ["events/other/orig/x.jpg"]


def test_event_ended_8_days_ago_is_not_reswept(conn, pool):
    eid = _event(conn, "ancient")
    repo.mark_ended(conn, eid, NOW - timedelta(days=8))
    storage = RecordingStorage()
    report = expiry.purge_expired_report(pool, storage, now=NOW)
    assert storage.calls == [] and report.reswept == []


def test_resweep_failure_counts_as_failed_and_does_not_stop_others(conn, pool, caplog):
    _event(conn, "bad", ended=True)
    _event(conn, "good", ended=True)
    new = _event(conn, "new", expires_at=NOW - timedelta(days=1))
    _photo(conn, new, "new", "a.jpg")
    storage = RecordingStorage(fail_for={"bad"})
    with caplog.at_level(logging.INFO, logger="spotme"):
        report = expiry.purge_expired_report(pool, storage, now=NOW)
    assert report.purged == ["new"] and report.failed == ["bad"] and report.reswept == ["good"]
    assert "RuntimeError" in caplog.text and "AKIASECRET" not in caplog.text


def test_recently_ended_events_boundary(conn):
    since = NOW - expiry.RESWEEP_WINDOW
    for slug, at in (
        ("at", since),
        ("before", since - timedelta(microseconds=1)),
        ("later", NOW),
        ("mid", since + timedelta(days=1)),
    ):
        repo.mark_ended(conn, _event(conn, slug), at)
    _event(conn, "live", expires_at=NOW - timedelta(days=1))  # expired, not ended
    assert [e.slug for e in repo.recently_ended_events(conn, since)] == ["at", "mid", "later"]
    assert expiry.RESWEEP_WINDOW == timedelta(days=7)


def test_purge_is_idempotent(conn, pool):
    eid = _event(conn, "old", expires_at=NOW - timedelta(days=1))
    _photo(conn, eid, "old", "a.jpg")
    storage = RecordingStorage()
    assert expiry.purge_expired(pool, storage, now=NOW) == ["old"]
    assert storage.calls == ["events/old/", "events/old/"]  # not re-swept in the same run
    report = expiry.purge_expired_report(pool, storage, now=NOW + timedelta(days=1))
    assert report.purged == [] and report.failed == [] and report.reswept == ["old"]
    assert storage.calls[2:] == ["events/old/"]  # only the cheap re-sweep, nothing else
    assert repo.get_event(conn, "old").ended_at == NOW  # first end time kept
    assert _count(conn, "photos", eid) == 0


def test_purge_is_a_no_op_for_future_events(conn, pool):
    fut = _event(conn, "future", expires_at=NOW + timedelta(seconds=1))
    _photo(conn, fut, "future", "a.jpg")
    forever = _event(conn, "forever", expires_at=None)
    _photo(conn, forever, "forever", "a.jpg")
    storage = RecordingStorage()
    _put_event_objects(storage, "future")
    assert expiry.purge_expired(pool, storage, now=NOW) == []
    assert storage.calls == []
    assert len(storage.objects) == 2
    assert _count(conn, "photos", fut) == 1 and _count(conn, "photos", forever) == 1
    assert repo.get_event(conn, "future").ended_at is None


def test_purge_deletes_photos_scoped_by_event(conn, pool):
    old = _event(conn, "old", expires_at=NOW - timedelta(days=1))
    # same object key in another event must not be touched
    _photo(conn, old, "old", "a.jpg")
    other = _event(conn, "other", expires_at=None)
    repo.add_photo(conn, other, "events/old/orig/a.jpg", "t", [seeded_vector(2)])
    expiry.purge_expired(pool, InMemoryStorage(), now=NOW)
    assert _count(conn, "photos", other) == 1 and _count(conn, "faces", other) == 1


def test_photo_insert_refused_after_purge(conn, pool):
    """An importer file in flight during the purge can never re-add rows to the ended event."""
    eid = _event(conn, "old", expires_at=NOW - timedelta(days=1))
    expiry.purge_expired(pool, InMemoryStorage(), now=NOW)
    with pytest.raises(repo.EventEnded):
        _photo(conn, eid, "old", "late.jpg")
    assert _count(conn, "photos", eid) == 0


def test_purge_default_now_is_current_time(conn, pool):
    _event(conn, "old", expires_at=datetime.now(UTC) - timedelta(seconds=5))
    assert expiry.purge_expired(pool, InMemoryStorage()) == ["old"]
    ended = repo.get_event(conn, "old").ended_at
    assert abs((ended - datetime.now(UTC)).total_seconds()) < 30


# -- CLI --------------------------------------------------------------------------------------


def test_cli_purge_expired_prints_counts_and_exit_0(conn, pool, capsys):
    eid = _event(conn, "old", expires_at=datetime.now(UTC) - timedelta(days=1))
    _photo(conn, eid, "old", "a.jpg")
    storage = InMemoryStorage()
    _put_event_objects(storage, "old")
    assert main(["purge-expired"], pool=pool, storage=storage) == 0
    assert "purged=1 failed=0" in capsys.readouterr().out
    assert storage.objects == {}
    assert repo.get_event(conn, "old").ended_at is not None


def test_cli_purge_expired_exit_1_when_an_event_failed(conn, pool, capsys):
    _event(conn, "bad", expires_at=datetime.now(UTC) - timedelta(days=2))
    _event(conn, "good", expires_at=datetime.now(UTC) - timedelta(days=1))
    rc = main(["purge-expired"], pool=pool, storage=RecordingStorage(fail_for={"bad"}))
    assert rc == 1
    assert "purged=1 failed=1" in capsys.readouterr().out


def test_cli_index_into_ended_event_fails_before_any_upload(conn, pool, tmp_path, capsys):
    for slug, kw in (("ended", {"ended": True}), ("expired", {"expires_at": PAST})):
        _event(conn, slug, **kw)
        Image.new("RGB", (64, 48)).save(tmp_path / "a.jpg", "JPEG")
        storage = InMemoryStorage()
        engine = FakeEngine({(64, 48): [FaceEmbedding(seeded_vector(1), 100.0)]})
        rc = main(["index", slug, str(tmp_path)], pool=pool, storage=storage, engine=engine)
        assert rc == 1
        assert "Event has ended." in capsys.readouterr().err
        assert storage.put_calls == [] and engine.calls == 0


def test_cli_purge_expired_does_not_build_the_face_engine(conn, pool, monkeypatch):
    from spotme import cli

    def boom():
        raise AssertionError("engine must not be built")

    monkeypatch.setattr(cli, "_build_engine", boom)
    assert main(["purge-expired"], pool=pool, storage=InMemoryStorage()) == 0


def test_cli_purge_expired_help_needs_no_database(monkeypatch, capsys):
    from spotme import cli

    monkeypatch.delenv("DATABASE_URL", raising=False)

    def no_pool():
        raise AssertionError("no DB for --help")

    monkeypatch.setattr(cli.db, "get_pool", no_pool)
    assert main(["purge-expired", "--help"]) == 0
    assert "purge-expired" in capsys.readouterr().out


def test_photo_insert_in_flight_during_purge_is_still_deleted(conn, pool):
    """An add_photo transaction open when the purge starts: the purge waits for it, then
    deletes its row too (no orphan rows for the kept events row)."""
    import os
    import threading

    import psycopg
    from pgvector.psycopg import register_vector

    eid = _event(conn, "old", expires_at=NOW - timedelta(days=1))
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as c2:
        c2.execute(f'SET search_path TO "{schema}", public')
        register_vector(c2)
        c2.commit()
        tx = c2.transaction()
        tx.__enter__()
        repo.add_photo(c2, eid, "events/old/orig/x.jpg", "t", [seeded_vector(1)])  # uncommitted
        result = []
        t = threading.Thread(
            target=lambda: result.append(expiry.purge_expired(pool, InMemoryStorage(), now=NOW))
        )
        t.start()
        t.join(timeout=1.0)
        assert t.is_alive()  # blocked on the event row lock held by the insert
        tx.__exit__(None, None, None)  # commit
        c2.commit()
        t.join(timeout=10)
    assert result == [["old"]]
    assert _count(conn, "photos", eid) == 0 and _count(conn, "faces", eid) == 0

import io
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image
from pillow_heif import register_heif_opener

from spotme import repo
from spotme.cli import main
from spotme.drive import DriveError, DriveFile
from spotme.engine import FaceEmbedding, FakeEngine, seeded_vector
from spotme.images import ImageError, downsize_original
from spotme.importer import ImportSummary, run_import
from spotme.storage import InMemoryStorage

register_heif_opener()

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
FOLDER = "folderid12345"


def _img(size=(64, 48), fmt="JPEG", **kw) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, fmt, **kw)
    return buf.getvalue()


class FakeDrive:
    def __init__(self, files=None, list_error=None):
        self.files: dict[str, tuple[DriveFile, bytes | DriveError]] = {}
        self.list_error = list_error
        self.skipped_folders: list[str] = []
        self.downloads: list[str] = []
        for fid, data in (files or {}).items():
            self.add(fid, data)

    def add(self, fid, data, mime="image/jpeg"):
        size = len(data) if isinstance(data, bytes) else None
        self.files[fid] = (DriveFile(fid, f"{fid}.jpg", mime, size), data)

    def list_images(self, folder_id):
        if self.list_error:
            raise DriveError(self.list_error)
        yield from [f for f, _ in self.files.values()]

    def download(self, fid):
        self.downloads.append(fid)
        data = self.files[fid][1]
        if isinstance(data, DriveError):
            raise data
        return data


def _engine():
    return FakeEngine(lambda _i: [FaceEmbedding(seeded_vector(1), area=100.0)])


def _no_face_engine():
    return FakeEngine(lambda _i: [])


@pytest.fixture
def event(conn):
    eid = repo.create_event(conn, "party", "Party")
    repo.set_event_admin_fields(conn, eid, FOLDER, NOW + timedelta(days=30))
    return eid


def _run(pool, drive, engine=None, storage=None, **kw):
    kw.setdefault("now", lambda: NOW)
    return run_import(
        "party",
        pool=pool,
        engine=engine or _engine(),
        storage=storage if storage is not None else InMemoryStorage(),
        drive=drive,
        **kw,
    )


def _job(conn, eid):
    return repo.latest_import_job(conn, eid)


def _photo_count(conn, eid):
    return conn.execute("SELECT count(*) FROM photos WHERE event_id = %s", (eid,)).fetchone()[0]


def test_imports_every_listed_image_and_records_counts_in_import_jobs(conn, pool, event):
    drive = FakeDrive({"fileaaaaaa1": _img(), "fileaaaaaa2": _img((80, 60))})
    storage = InMemoryStorage()
    s = _run(pool, drive, storage=storage)
    assert s == ImportSummary(total=2, imported=2, skipped=0, no_face=0, failed=0, error=None)
    assert _photo_count(conn, event) == 2
    assert sorted(storage.objects) == [
        "events/party/orig/fileaaaaaa1.jpg",
        "events/party/orig/fileaaaaaa2.jpg",
        "events/party/thumb/fileaaaaaa1.jpg",
        "events/party/thumb/fileaaaaaa2.jpg",
    ]
    j = _job(conn, event)
    assert (j.state, j.total, j.done, j.failed, j.skipped, j.error) == ("done", 2, 2, 0, 0, None)
    assert j.started_at == NOW and j.finished_at == NOW


def test_re_running_skips_files_already_imported_idempotent_by_source_id(conn, pool, event):
    drive = FakeDrive({"fileaaaaaa1": _img()})
    storage = InMemoryStorage()
    _run(pool, drive, storage=storage)
    puts = len(storage.put_calls)
    drive.downloads.clear()
    s = _run(pool, drive, storage=storage)
    assert (s.imported, s.skipped) == (0, 1)
    assert len(storage.put_calls) == puts and drive.downloads == []
    assert _photo_count(conn, event) == 1
    assert _job(conn, event).skipped == 1


def test_new_files_added_later_are_imported_on_sync(conn, pool, event):
    drive = FakeDrive({"fileaaaaaa1": _img()})
    _run(pool, drive)
    drive.add("fileaaaaaa2", _img())
    s = _run(pool, drive)
    assert (s.total, s.imported, s.skipped) == (2, 1, 1)
    assert _photo_count(conn, event) == 2


def test_one_failing_download_does_not_abort_the_batch_and_is_counted_failed(conn, pool, event):
    drive = FakeDrive({"fileaaaaaa1": DriveError("download_failed"), "fileaaaaaa2": _img()})
    drive.add("fileaaaaaa3", b"not an image")
    s = _run(pool, drive)
    assert (s.imported, s.failed, s.error) == (1, 2, None)
    j = _job(conn, event)
    assert j.state == "done" and j.failed == 2 and j.done == 1


def test_photo_with_no_face_is_stored_but_counted_no_face(conn, pool, event):
    s = _run(pool, FakeDrive({"fileaaaaaa1": _img()}), engine=_no_face_engine())
    assert (s.imported, s.no_face, s.failed) == (1, 1, 0)
    assert _photo_count(conn, event) == 1
    assert conn.execute("SELECT count(*) FROM faces").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("not_found", "Folder not found. Check the link."),
        ("not_shared", "Folder is not shared. Set it to 'anyone with the link' and sync again."),
        ("quota", "Google Drive rate limit. Try again later."),
        ("download_failed", "Could not read the Drive folder."),
        ("too_large", "Could not read the Drive folder."),
    ],
)
def test_folder_error_marks_job_failed_with_a_friendly_error(conn, pool, event, code, message):
    s = _run(pool, FakeDrive(list_error=code))
    assert s.error == message and s.imported == 0
    j = _job(conn, event)
    assert (j.state, j.error) == ("failed", message) and j.finished_at == NOW


def test_event_deleted_mid_import_stops_without_error(conn, pool, event):
    drive = FakeDrive({f"file{i:07d}x": _img() for i in range(30)})
    deleted = []

    class DeletingEngine(FakeEngine):
        def embed_faces(self, image):
            if self.calls == 24 and not deleted:
                conn.execute("UPDATE events SET ended_at = now() WHERE id = %s", (event,))
                deleted.append(1)
            return super().embed_faces(image)

    eng = DeletingEngine(lambda _i: [FaceEmbedding(seeded_vector(1), area=1.0)])
    s = _run(pool, drive, engine=eng)
    assert s.error == "Event removed or ended."
    assert 20 < s.imported < 30
    j = _job(conn, event)
    assert j.state == "failed" and j.error == "Event removed or ended."


def test_originals_are_downsized_to_2560_px_and_stored_as_jpeg(conn, pool, event):
    storage = InMemoryStorage()
    big = _img((3200, 1600), "PNG")
    _run(pool, FakeDrive({"fileaaaaaa1": big}), storage=storage)
    data, ctype = storage.objects["events/party/orig/fileaaaaaa1.jpg"]
    im = Image.open(io.BytesIO(data))
    assert im.format == "JPEG" and ctype == "image/jpeg" and im.size == (2560, 1280)
    thumb = Image.open(io.BytesIO(storage.objects["events/party/thumb/fileaaaaaa1.jpg"][0]))
    assert max(thumb.size) == 400


def test_heic_input_becomes_jpeg(conn, pool, event):
    storage = InMemoryStorage()
    drive = FakeDrive()
    drive.add("fileaaaaaa1", _img((64, 48), "HEIF"), mime="image/heic")
    s = _run(pool, drive, storage=storage)
    assert s.imported == 1
    data, ctype = storage.objects["events/party/orig/fileaaaaaa1.jpg"]
    assert Image.open(io.BytesIO(data)).format == "JPEG" and ctype == "image/jpeg"


def test_second_concurrent_job_raises_import_already_running(conn, pool, event):
    repo.start_import_job(conn, event)
    with pytest.raises(repo.ImportAlreadyRunning):
        _run(pool, FakeDrive({"fileaaaaaa1": _img()}))


def test_given_queued_job_id_is_used(conn, pool, event):
    jid = repo.start_import_job(conn, event)
    _run(pool, FakeDrive({"fileaaaaaa1": _img()}), job_id=jid)
    j = _job(conn, event)
    assert j.id == jid and j.state == "done"


def test_progress_rows_are_updated_mid_run(conn, pool, event):
    seen = []

    class Spy(FakeEngine):
        def embed_faces(self, image):
            seen.append(_job(conn, event))
            return super().embed_faces(image)

    drive = FakeDrive({f"file{i:07d}x": _img() for i in range(12)})
    _run(pool, drive, engine=Spy(lambda _i: [FaceEmbedding(seeded_vector(1), area=1.0)]))
    assert seen[0].state == "running" and seen[0].total == 12
    assert seen[-1].done == 10  # progress written after the 10th file
    assert _job(conn, event).done == 12


def test_crash_marks_job_failed_and_reraises(conn, pool, event):
    class Boom(FakeDrive):
        def list_images(self, folder_id):
            raise RuntimeError("secret-key-123")

    with pytest.raises(RuntimeError):
        _run(pool, Boom())
    j = _job(conn, event)
    assert (j.state, j.error) == ("failed", "Import crashed.") and j.finished_at is not None


@pytest.mark.parametrize("how", ["ended", "expired"])
def test_ended_or_expired_event_fails_job_and_imports_nothing(conn, pool, event, how):
    if how == "ended":
        conn.execute("UPDATE events SET ended_at = now() WHERE id = %s", (event,))
    else:
        repo.set_event_admin_fields(conn, event, FOLDER, NOW - timedelta(seconds=1))
    drive = FakeDrive({"fileaaaaaa1": _img()})
    s = _run(pool, drive)
    assert s.error == "Event has ended." and drive.downloads == []
    assert _job(conn, event).error == "Event has ended."
    assert _photo_count(conn, event) == 0


def test_missing_drive_folder_id_fails_job(conn, pool):
    eid = repo.create_event(conn, "party", "Party")
    s = _run(pool, FakeDrive())
    assert s.error == "No Drive folder set."
    assert _job(conn, eid).state == "failed"


def test_missing_event_raises_lookup_error(conn, pool):
    with pytest.raises(LookupError):
        run_import(
            "nope", pool=pool, engine=_engine(), storage=InMemoryStorage(), drive=FakeDrive()
        )


# -- downsize_original ---------------------------------------------------------------------


def test_downsize_large_image_shrinks_to_max_side():
    data, ctype = downsize_original(_img((4000, 1000), "PNG"))
    im = Image.open(io.BytesIO(data))
    assert ctype == "image/jpeg" and im.format == "JPEG" and im.size == (2560, 640)


def test_downsize_tiny_image_keeps_dimensions():
    data, _ = downsize_original(_img((64, 48)))
    assert Image.open(io.BytesIO(data)).size == (64, 48)


def test_downsize_strips_exif_but_applies_orientation():
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90
    exif[0x010F] = "CameraMaker"
    src = _img((100, 40), "JPEG", exif=exif.tobytes())
    data, _ = downsize_original(src)
    im = Image.open(io.BytesIO(data))
    assert im.size == (40, 100)
    assert not im.getexif() and "exif" not in im.info


def test_downsize_heic_becomes_jpeg():
    data, ctype = downsize_original(_img((64, 48), "HEIF"))
    assert ctype == "image/jpeg" and Image.open(io.BytesIO(data)).format == "JPEG"


def test_downsize_corrupt_bytes_raise_image_error():
    with pytest.raises(ImageError):
        downsize_original(b"garbage")


# -- CLI -----------------------------------------------------------------------------------


def test_cli_help_needs_no_db_or_models(capsys):
    assert main(["import-drive", "--help"]) == 0
    assert "--job-id" in capsys.readouterr().out


def test_cli_missing_drive_key_exits_1(pool, event, monkeypatch, capsys):
    monkeypatch.delenv("DRIVE_API_KEY", raising=False)
    from spotme import config

    if hasattr(config.get_settings, "cache_clear"):
        config.get_settings.cache_clear()
    rc = main(["import-drive", "party"], engine=_engine(), storage=InMemoryStorage(), pool=pool)
    assert rc == 1 and "DRIVE_API_KEY is not set" in capsys.readouterr().err


def test_cli_runs_import_and_exit_codes(conn, pool, event, capsys):
    drive = FakeDrive({"fileaaaaaa1": _img()})
    args = ["import-drive", "party"]
    rc = main(args, engine=_engine(), storage=InMemoryStorage(), pool=pool, drive=drive)
    assert rc == 0
    assert "imported=1 skipped=0 no_face=0 failed=0" in capsys.readouterr().out
    bad = FakeDrive(list_error="not_found")
    rc = main(args, engine=_engine(), storage=InMemoryStorage(), pool=pool, drive=bad)
    assert rc == 1
    rc = main(
        ["import-drive", "nope"],
        engine=_engine(),
        storage=InMemoryStorage(),
        pool=pool,
        drive=drive,
    )
    assert rc == 1


# -- fix round 1 ---------------------------------------------------------------------------


def _mid_run_engine(trigger_call, action):
    fired = []

    class E(FakeEngine):
        def embed_faces(self, image):
            if self.calls == trigger_call and not fired:
                fired.append(1)
                action()
            return super().embed_faces(image)

    return E(lambda _i: [FaceEmbedding(seeded_vector(1), area=1.0)])


@pytest.mark.parametrize("how", ["ended", "expired", "deleted"])
def test_event_gone_mid_run_stops_before_next_file(conn, pool, event, how):
    def act():
        if how == "ended":
            conn.execute("UPDATE events SET ended_at = now() WHERE id = %s", (event,))
        elif how == "expired":
            conn.execute(
                "UPDATE events SET expires_at = %s WHERE id = %s", (NOW - timedelta(days=1), event)
            )
        else:
            conn.execute("DELETE FROM events WHERE id = %s", (event,))

    drive = FakeDrive({f"file{i:07d}x": _img() for i in range(6)})
    storage = InMemoryStorage()
    s = _run(pool, drive, engine=_mid_run_engine(2, act), storage=storage)
    assert s.error == "Event removed or ended."
    # file 3 was already in flight when the event went away; nothing after it is stored
    assert len(drive.downloads) == 3
    if how in ("ended", "deleted"):
        # purged or removed: the in-flight row is refused and the event's objects are removed
        assert storage.objects == {}
    if how == "ended":
        assert _photo_count(conn, event) == 2  # rows from before; the purge job deletes them
    if how == "expired":
        assert len(storage.objects) == 6
        assert _photo_count(conn, event) == 3
    if how != "deleted":
        assert _job(conn, event).state == "failed"


def test_sigterm_marks_job_failed(conn, pool, event):
    import os
    import signal

    class Killer(FakeDrive):
        def download(self, fid):
            os.kill(os.getpid(), signal.SIGTERM)
            return super().download(fid)

    previous = signal.getsignal(signal.SIGTERM)
    drive = Killer({"fileaaaaaa1": _img()})
    with pytest.raises(SystemExit) as exc:
        main(
            ["import-drive", "party"],
            engine=_engine(),
            storage=InMemoryStorage(),
            pool=pool,
            drive=drive,
        )
    assert exc.value.code == 143
    assert signal.getsignal(signal.SIGTERM) == previous
    j = _job(conn, event)
    assert (j.state, j.error) == ("failed", "Import crashed.") and j.finished_at is not None


def test_per_file_failure_logs_one_secret_free_line(conn, pool, event, capsys):
    drive = FakeDrive({"fileaaaaaa1": DriveError("download_failed"), "fileaaaaaa2": _img()})
    drive.add("fileaaaaaa3", b"junk")

    class Leaky(FakeEngine):
        def embed_faces(self, image):
            raise RuntimeError("https://x/?key=SECRET postgresql://u:pw@h/db")

    drive.add("fileaaaaaa4", _img())
    eng = Leaky({})
    _run(pool, drive, engine=eng)
    err = capsys.readouterr().err
    assert "spotme: drive file fileaaaaaa1 failed: download_failed" in err
    assert "spotme: drive file fileaaaaaa3 failed: corrupt" in err
    assert "spotme: drive file fileaaaaaa4 failed: RuntimeError" in err
    assert "SECRET" not in err and "pw@" not in err


def test_oversize_by_listed_size_is_skipped_but_download_too_large_fails(conn, pool, event):
    drive = FakeDrive({"fileaaaaaa1": _img(), "fileaaaaaa2": DriveError("too_large")})
    f, data = drive.files["fileaaaaaa1"]
    drive.files["fileaaaaaa1"] = (DriveFile(f.id, f.name, f.mime, 40_000_001), data)
    s = _run(pool, drive)
    assert (s.skipped, s.failed, s.imported) == (1, 1, 0)
    assert drive.downloads == ["fileaaaaaa2"]


def test_failure_setting_running_state_marks_job_failed(conn, pool, event, monkeypatch):
    real = repo.update_import_job
    calls = []

    def flaky(c, job_id, **fields):
        if fields.get("state") == "running" and not calls:
            calls.append(1)
            raise RuntimeError("db hiccup")
        return real(c, job_id, **fields)

    monkeypatch.setattr(repo, "update_import_job", flaky)
    with pytest.raises(RuntimeError):
        _run(pool, FakeDrive({"fileaaaaaa1": _img()}))
    j = _job(conn, event)
    assert (j.state, j.error) == ("failed", "Import crashed.") and j.finished_at is not None


def test_event_deleted_mid_import_cleans_the_prefix(conn, pool, event):
    def act():
        conn.execute("DELETE FROM events WHERE id = %s", (event,))

    drive = FakeDrive({f"file{i:07d}x": _img() for i in range(4)})
    storage = InMemoryStorage()
    s = _run(pool, drive, engine=_mid_run_engine(2, act), storage=storage)
    assert s.error == "Event removed or ended."
    assert storage.objects == {}  # EventEnded (not an FK error) ran the prefix cleanup


def test_cli_setup_failure_with_job_id_marks_job_failed(conn, pool, event, monkeypatch, capsys):
    jid = repo.start_import_job(conn, event)
    monkeypatch.delenv("DRIVE_API_KEY", raising=False)
    from spotme import config

    if hasattr(config.get_settings, "cache_clear"):
        config.get_settings.cache_clear()
    rc = main(
        ["import-drive", "party", "--job-id", str(jid)],
        engine=_engine(),
        storage=InMemoryStorage(),
        pool=pool,
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "DRIVE_API_KEY is not set" in err
    j = _job(conn, event)
    assert (j.state, j.error) == ("failed", "Import could not start.")
    assert j.finished_at is not None


def test_cli_marking_failure_never_masks_the_original_error(conn, pool, event, monkeypatch, capsys):
    jid = repo.start_import_job(conn, event)
    monkeypatch.delenv("DRIVE_API_KEY", raising=False)
    from spotme import config

    if hasattr(config.get_settings, "cache_clear"):
        config.get_settings.cache_clear()

    def boom(*a, **k):
        raise RuntimeError("postgresql://u:pw@h/db")

    monkeypatch.setattr(repo, "fail_import_job", boom)
    rc = main(
        ["import-drive", "party", "--job-id", str(jid)],
        engine=_engine(),
        storage=InMemoryStorage(),
        pool=pool,
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "DRIVE_API_KEY is not set" in err and "pw@h" not in err

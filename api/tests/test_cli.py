import re

import pytest
from PIL import Image

from spotme import repo
from spotme.cli import INDEX_DET_MAX_SIDE, main, photo_names
from spotme.engine import FaceEmbedding, FakeEngine, seeded_vector
from spotme.storage import InMemoryStorage


def _jpg(path, size=(64, 48)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (200, 30, 30)).save(path, "JPEG")


def _engine(*sizes):
    """FakeEngine: one face (vector seeded by width) for the listed (w, h) sizes, else none."""
    return FakeEngine({s: [FaceEmbedding(seeded_vector(s[0]), area=100.0)] for s in sizes})


def _run(argv, pool, engine=None, storage=None):
    return main(
        argv,
        engine=engine or _engine(),
        storage=storage if storage is not None else InMemoryStorage(),
        pool=pool,
    )


def _face_count(conn, slug):
    return conn.execute(
        "SELECT count(*) FROM faces f JOIN events e ON e.id = f.event_id WHERE e.slug = %s",
        (slug,),
    ).fetchone()[0]


def _photos(conn, slug):
    return conn.execute(
        "SELECT p.key, p.thumb_key FROM photos p JOIN events e ON e.id = p.event_id "
        "WHERE e.slug = %s ORDER BY p.key",
        (slug,),
    ).fetchall()


@pytest.fixture
def event(conn, pool):
    assert _run(["create-event", "party", "Party"], pool) == 0
    return "party"


def test_index_uploads_original_and_thumbnail_and_stores_faces(conn, pool, event, tmp_path, capsys):
    _jpg(tmp_path / "a.jpg", (64, 48))
    storage = InMemoryStorage()
    rc = _run(["index", event, str(tmp_path)], pool, engine=_engine((64, 48)), storage=storage)
    assert rc == 0
    assert sorted(storage.objects) == ["events/party/orig/a.jpg", "events/party/thumb/a.jpg.jpg"]
    assert storage.objects["events/party/orig/a.jpg"][0] == (tmp_path / "a.jpg").read_bytes()
    assert storage.objects["events/party/orig/a.jpg"][1] == "image/jpeg"
    assert storage.objects["events/party/thumb/a.jpg.jpg"][1] == "image/jpeg"
    assert _photos(conn, event) == [("events/party/orig/a.jpg", "events/party/thumb/a.jpg.jpg")]
    assert _face_count(conn, event) == 1
    assert "indexed=1 skipped=0 no_face=0 failed=0" in capsys.readouterr().out


def test_index_is_idempotent(conn, pool, event, tmp_path, capsys):
    _jpg(tmp_path / "a.jpg", (64, 48))
    _jpg(tmp_path / "b.jpg", (80, 60))
    storage = InMemoryStorage()
    engine = _engine((64, 48), (80, 60))
    assert _run(["index", event, str(tmp_path)], pool, engine, storage) == 0
    puts_after_first = len(storage.put_calls)
    calls_after_first = engine.calls
    assert puts_after_first == 4
    capsys.readouterr()
    assert _run(["index", event, str(tmp_path)], pool, engine, storage) == 0
    assert len(storage.put_calls) == puts_after_first  # nothing re-uploaded
    assert engine.calls == calls_after_first  # expensive work skipped too
    assert len(_photos(conn, event)) == 2
    assert _face_count(conn, event) == 2
    assert "indexed=0 skipped=2 no_face=0 failed=0" in capsys.readouterr().out


def test_index_photo_with_no_faces_still_listed(conn, pool, event, tmp_path, capsys):
    _jpg(tmp_path / "empty.jpg", (50, 50))
    storage = InMemoryStorage()
    assert _run(["index", event, str(tmp_path)], pool, _engine(), storage) == 0
    assert len(_photos(conn, event)) == 1
    assert _face_count(conn, event) == 0
    assert "events/party/orig/empty.jpg" in storage.objects
    assert "indexed=1 skipped=0 no_face=1 failed=0" in capsys.readouterr().out


def test_index_skips_unreadable_file_and_reports_it(conn, pool, event, tmp_path, capsys):
    _jpg(tmp_path / "good.jpg", (64, 48))
    (tmp_path / "broken.jpg").write_bytes(b"this is not an image")
    storage = InMemoryStorage()
    rc = _run(["index", event, str(tmp_path)], pool, _engine((64, 48)), storage)
    out = capsys.readouterr()
    assert rc == 1  # a failure happened, scripts should notice
    assert "indexed=1 skipped=0 no_face=0 failed=1" in out.out
    assert "broken.jpg" in out.out + out.err
    assert [k for k, _ in _photos(conn, event)] == ["events/party/orig/good.jpg"]
    assert "events/party/orig/broken.jpg" not in storage.objects


def test_upload_failure_leaves_no_db_row(conn, pool, event, tmp_path, capsys):
    class Boom(InMemoryStorage):
        def put(self, key, data, content_type):
            if "/thumb/" in key:
                raise OSError("network down")
            super().put(key, data, content_type)

    _jpg(tmp_path / "a.jpg", (64, 48))
    rc = _run(["index", event, str(tmp_path)], pool, _engine((64, 48)), Boom())
    assert rc == 1
    assert _photos(conn, event) == []
    assert "failed=1" in capsys.readouterr().out


def test_index_scans_recursively_and_ignores_other_files(conn, pool, event, tmp_path):
    _jpg(tmp_path / "top.JPG", (64, 48))
    _jpg(tmp_path / "sub" / "deep.png", (64, 48))
    (tmp_path / "notes.txt").write_text("hi")
    (tmp_path / ".DS_Store").write_bytes(b"x")
    storage = InMemoryStorage()
    assert _run(["index", event, str(tmp_path)], pool, _engine(), storage) == 0
    assert sorted(k for k, _ in _photos(conn, event)) == [
        "events/party/orig/sub__deep.png",
        "events/party/orig/top.JPG",
    ]
    assert storage.objects["events/party/orig/sub__deep.png"][1] == "image/png"


def test_index_unknown_event_errors(pool, tmp_path, capsys):
    rc = _run(["index", "nope", str(tmp_path)], pool)
    assert rc == 1
    assert "nope" in capsys.readouterr().err


def test_index_missing_folder_is_usage_error(pool, event, tmp_path, capsys):
    rc = _run(["index", event, str(tmp_path / "missing")], pool)
    assert rc == 2
    assert "not a folder" in capsys.readouterr().err


def test_photo_names_sanitised_urlsafe_and_disambiguated(tmp_path):
    rels = ["a b.jpg", "a_b.jpg", "x/y z.png", "x__y_z.png", "ünï.jpg", "ok-1.2_3.jpeg"]
    for r in rels:
        _jpg(tmp_path / r)
    names = photo_names(tmp_path)
    assert len(names) == len(rels)
    assert len(set(names.values())) == len(rels)  # no key collisions
    for name in names.values():
        assert re.fullmatch(r"[A-Za-z0-9._-]+", name)
    again = photo_names(tmp_path)
    assert again == names  # deterministic
    by_rel = {p.relative_to(tmp_path).as_posix(): n for p, n in names.items()}
    assert by_rel["ok-1.2_3.jpeg"] == "ok-1.2_3.jpeg"  # untouched names stay readable
    assert by_rel["a b.jpg"] != by_rel["a_b.jpg"]
    assert by_rel["x/y z.png"] != by_rel["x__y_z.png"]


def test_delete_event_removes_rows_and_storage_prefix(conn, pool, event, tmp_path, capsys):
    _jpg(tmp_path / "a.jpg", (64, 48))
    storage = InMemoryStorage()
    storage.put("events/other/orig/keep.jpg", b"k", "image/jpeg")
    _run(["index", event, str(tmp_path)], pool, _engine((64, 48)), storage)
    capsys.readouterr()
    assert _run(["delete-event", event, "--yes"], pool, storage=storage) == 0
    assert repo.get_event(conn, event) is None
    assert _face_count(conn, event) == 0
    assert list(storage.objects) == ["events/other/orig/keep.jpg"]
    out = capsys.readouterr().out
    assert "1 photo" in out and "events/party/" in out


def test_delete_event_asks_for_confirmation(conn, pool, event, monkeypatch):
    storage = InMemoryStorage()
    storage.put("events/party/orig/a.jpg", b"1", "image/jpeg")
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    assert _run(["delete-event", event], pool, storage=storage) == 1
    assert repo.get_event(conn, event) is not None
    assert storage.objects
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    assert _run(["delete-event", event], pool, storage=storage) == 0
    assert repo.get_event(conn, event) is None
    assert not storage.objects


def test_delete_unknown_event_errors(pool, capsys):
    assert _run(["delete-event", "ghost", "--yes"], pool) == 1
    assert "ghost" in capsys.readouterr().err


def test_random_slug_is_unguessable_length(conn, pool, capsys, monkeypatch):
    monkeypatch.delenv("PUBLIC_WEB_URL", raising=False)
    assert _run(["create-event", "--random-slug", "Wedding"], pool) == 0
    out = capsys.readouterr().out
    slug = re.search(r"slug: (\S+)", out).group(1)
    assert len(slug) >= 16
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", slug)
    assert repo.get_event(conn, slug).name == "Wedding"
    assert "guest url" not in out
    assert _run(["create-event", "--random-slug", "Other"], pool) == 0
    assert slug not in capsys.readouterr().out


def test_create_event_prints_guest_url_when_configured(pool, capsys, monkeypatch):
    monkeypatch.setenv("PUBLIC_WEB_URL", "https://spotme.example.com/")
    assert _run(["create-event", "gala", "Gala"], pool) == 0
    assert "https://spotme.example.com/e/gala" in capsys.readouterr().out


def test_duplicate_slug_is_friendly_error(pool, event, capsys):
    rc = _run(["create-event", event, "Again"], pool)
    err = capsys.readouterr().err
    assert rc == 2
    assert "already exists" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("slug", ["has space", "bad/slug", "x" * 65, "ünï"])
def test_invalid_slug_is_usage_error(pool, slug, capsys):
    assert _run(["create-event", slug, "N"], pool) == 2
    assert "slug" in capsys.readouterr().err


def test_create_event_argument_counts(pool):
    assert _run(["create-event", "only-one"], pool) == 2
    assert _run(["create-event", "--random-slug", "a", "b"], pool) == 2


def test_list_events(pool, event, capsys):
    capsys.readouterr()
    assert _run(["list"], pool) == 0
    out = capsys.readouterr().out
    assert "party" in out and "Party" in out


def test_missing_command_is_usage_error(pool):
    assert _run([], pool) == 2


def test_index_uses_wide_detection_constant():
    assert INDEX_DET_MAX_SIDE > 640


def test_missing_r2_config_names_variables_not_values(pool, event, tmp_path, monkeypatch, capsys):
    for var in ("R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("SPOTME_ENGINE", "fake")
    # no storage injected -> built from env, which is incomplete
    rc = main(["index", event, str(tmp_path)], pool=pool)
    err = capsys.readouterr().err
    assert rc == 1
    assert "R2_BUCKET" in err

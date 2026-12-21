"""One end-to-end chain over the real wiring: create -> sync -> CLI import -> guest -> expiry."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from test_importer import FakeDrive, _img

from spotme import expiry, repo
from spotme.cli import main
from spotme.config import Settings
from spotme.engine import FaceEmbedding, FakeEngine, seeded_vector
from spotme.jobs import CloudRunJobRunner, FakeJobRunner
from spotme.routes import create_app
from spotme.storage import InMemoryStorage

SECRET = "s3cret-admin-value-0123456789-abcdefghij"  # >= 32 chars
AUTH = {"X-Admin-Secret": SECRET}
FOLDER = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"
DRIVE_URL = f"https://drive.google.com/drive/folders/{FOLDER}?usp=sharing"
BASE = "https://cdn.example.com"


def _settings() -> Settings:
    return Settings(
        database_url="",
        allowed_origins=["https://app.example.com"],
        rate_limit="100/minute",
        match_threshold=0.9,
        r2_endpoint_url="",
        r2_access_key_id="",
        r2_secret_access_key="",
        r2_bucket="",
        public_base_url=BASE + "/",
        admin_secret=SECRET,
    )


def test_create_sync_import_find_me_then_expiry(conn, pool):
    engine = FakeEngine(lambda _i: [FaceEmbedding(seeded_vector(1), area=100.0)])
    storage = InMemoryStorage()
    runner = FakeJobRunner()
    client = TestClient(create_app(_settings(), engine, pool, storage=storage, runner=runner))

    # (i) admin creates the event
    r = client.post("/admin/events", json={"name": "Chain", "drive_url": DRIVE_URL}, headers=AUTH)
    assert r.status_code == 201
    slug = r.json()["slug"]

    # (ii) sync hands (slug, job_id) to the runner
    r = client.post(f"/admin/events/{slug}/sync", headers=AUTH)
    assert r.status_code == 202
    [(ran_slug, job_id)] = runner.calls
    assert ran_slug == slug and r.json()["job_id"] == job_id

    # (iii) the CLI runs with the real Cloud Run args builder
    drive = FakeDrive({"fileaaaaaa1": _img(), "fileaaaaaa2": _img((80, 60))})
    argv = CloudRunJobRunner._args(slug, job_id)
    rc = main(argv, engine=engine, storage=storage, pool=pool, drive=drive)
    assert rc == 0

    # (iv) admin sees the finished job
    got = client.get(f"/admin/events/{slug}", headers=AUTH).json()
    assert got["import"]["state"] == "done" and got["import"]["done"] == 2
    assert got["photo_count"] == 2

    # (v) a guest finds both photos at the public URLs
    r = client.post(f"/events/{slug}/find-me", files={"file": ("s.jpg", _img(), "image/jpeg")})
    assert r.status_code == 200
    photos = r.json()["photos"]
    assert {p["url"] for p in photos} == {
        f"{BASE}/events/{slug}/orig/fileaaaaaa1.jpg",
        f"{BASE}/events/{slug}/orig/fileaaaaaa2.jpg",
    }
    assert {p["thumb_url"] for p in photos} == {
        f"{BASE}/events/{slug}/thumb/fileaaaaaa1.jpg",
        f"{BASE}/events/{slug}/thumb/fileaaaaaa2.jpg",
    }
    assert any(k.startswith(f"events/{slug}/") for k in storage.objects)

    # (vi) after expiry the purge removes everything and the event answers 410
    conn.execute(
        "UPDATE events SET expires_at = %s WHERE slug = %s",
        (datetime.now(UTC) - timedelta(days=1), slug),
    )
    report = expiry.purge_expired_report(pool, storage)
    assert not report.failed
    assert not [k for k in storage.objects if k.startswith(f"events/{slug}/")]
    assert client.get(f"/events/{slug}").status_code == 410
    assert client.post(f"/admin/events/{slug}/sync", headers=AUTH).status_code == 410
    assert repo.get_event(conn, slug).ended_at is not None

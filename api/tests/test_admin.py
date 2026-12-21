import hmac
import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from spotme import admin, jobs, repo
from spotme.config import Settings
from spotme.engine import FakeEngine, seeded_vector
from spotme.jobs import CloudRunJobRunner, FakeJobRunner, JobStartError, MetadataTokenProvider
from spotme.routes import create_app
from spotme.storage import InMemoryStorage

SECRET = "s3cret-admin-value-0123456789-abcdefghij"  # >= 32 chars
ORIGIN = "https://app.example.com"
FOLDER = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"
DRIVE_URL = f"https://drive.google.com/drive/folders/{FOLDER}?usp=sharing"
JOB_NAME = "projects/wedding-management-480322/locations/europe-west3/jobs/spotme-import"
AUTH = {"X-Admin-Secret": SECRET}


def make_settings(**kw) -> Settings:
    d = dict(
        database_url="",
        allowed_origins=[ORIGIN],
        rate_limit="1/minute",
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


class RecordingStorage(InMemoryStorage):
    def __init__(self, log=None, fail=False):
        super().__init__()
        self.log = log if log is not None else []
        self.fail = fail
        self.deleted: list[str] = []

    def delete_prefix(self, prefix):
        self.log.append(("r2", prefix))
        if self.fail:
            raise RuntimeError(f"boom {prefix} key=AKIASECRET")
        self.deleted.append(prefix)
        super().delete_prefix(prefix)


@pytest.fixture
def storage():
    return RecordingStorage()


@pytest.fixture
def runner():
    return FakeJobRunner()


@pytest.fixture
def make_client(pool, storage, runner):
    def _make(storage=storage, runner=runner, **kw):
        app = create_app(make_settings(**kw), FakeEngine({}), pool, storage=storage, runner=runner)
        return TestClient(app)

    return _make


@pytest.fixture
def client(make_client):
    return make_client()


def _event(conn, slug="ev", name="Ev", folder=FOLDER, expires_in=timedelta(days=10)):
    eid = repo.create_event(conn, slug, name)
    repo.set_event_admin_fields(
        conn, eid, folder, datetime.now(UTC) + expires_in if expires_in is not None else None
    )
    return eid


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


ROUTES = [
    ("GET", "/admin/events", None),
    ("POST", "/admin/events", {"name": "X", "drive_url": DRIVE_URL}),
    ("GET", "/admin/events/ev", None),
    ("POST", "/admin/events/ev/sync", None),
    ("POST", "/admin/events/ev/extend", {"days": 3}),
    ("DELETE", "/admin/events/ev", None),
]


# -- auth --------------------------------------------------------------------------------


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_admin_routes_404_when_admin_secret_unset(conn, make_client, method, path, body):
    _event(conn)
    c = make_client(admin_secret="")
    for headers in ({}, AUTH, {"X-Admin-Secret": ""}):
        r = c.request(method, path, json=body, headers=headers)
        assert r.status_code == 404
        assert r.json() == {"error": "not_found"}
    assert repo.get_event(conn, "ev") is not None  # nothing was deleted


def test_admin_unset_404_even_for_unknown_admin_paths_and_methods(make_client):
    c = make_client(admin_secret="")
    for method, path in [("PUT", "/admin/events"), ("GET", "/admin"), ("GET", "/admin/x/y")]:
        r = c.request(method, path, headers=AUTH)
        assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_admin_unset_404_before_body_parsing(make_client):
    r = make_client(admin_secret="").post(
        "/admin/events", content=b"{not json", headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 404


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_401_without_secret_and_with_wrong_secret(conn, client, method, path, body):
    _event(conn)
    for headers in (
        {},
        {"X-Admin-Secret": ""},
        {"X-Admin-Secret": SECRET + "x"},
        {"X-Admin-Secret": SECRET[:-1]},
        {"X-Admin-Secret": "wrong"},
        {"X-Admin-Secret": "sécret".encode()},  # non-ASCII bytes on the wire
    ):
        r = client.request(method, path, json=body, headers=headers)
        assert r.status_code == 401, headers
        assert r.json() == {"error": "unauthorized"}
    assert repo.get_event(conn, "ev") is not None


def test_401_before_body_parsing(client):
    r = client.post(
        "/admin/events", content=b"{not json", headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 401


def test_secret_compare_uses_compare_digest(client, monkeypatch):
    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((type(a), type(b)))
        return real(a, b)

    monkeypatch.setattr(admin.hmac, "compare_digest", spy)
    assert client.get("/admin/events", headers={"X-Admin-Secret": "nope"}).status_code == 401
    assert client.get("/admin/events", headers=AUTH).status_code == 200
    assert calls and all(t == (bytes, bytes) for t in calls)


def test_non_ascii_secret_matches_utf8_header(make_client):
    c = make_client(admin_secret="pässwörd-0123456789-0123456789-0123")
    ok = c.get(
        "/admin/events", headers={"X-Admin-Secret": "pässwörd-0123456789-0123456789-0123".encode()}
    )
    assert ok.status_code == 200
    assert c.get("/admin/events", headers={"X-Admin-Secret": b"p\xe4ss"}).status_code == 401


def test_admin_responses_are_no_store(client):
    assert client.get("/admin/events", headers=AUTH).headers["cache-control"] == "no-store"
    assert client.get("/admin/events").headers["cache-control"] == "no-store"


def test_secret_never_echoed_or_logged(conn, client, caplog):
    _event(conn)
    with caplog.at_level(logging.DEBUG):
        texts = [
            client.request(m, p, json=b, headers={"X-Admin-Secret": SECRET + "x"}).text
            for m, p, b in ROUTES
        ]
        texts += [client.request(m, p, json=b, headers=AUTH).text for m, p, b in ROUTES]
    for t in texts:
        assert SECRET not in t
    assert SECRET not in caplog.text


def test_guest_cors_does_not_allow_x_admin_secret_header(client):
    pre = client.options(
        "/admin/events",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-admin-secret",
        },
    )
    allowed = pre.headers.get("access-control-allow-headers", "").lower()
    assert pre.status_code != 200 or "x-admin-secret" not in allowed
    assert "x-admin-secret" not in allowed


def test_admin_routes_are_not_guest_rate_limited(client):
    # rate_limit is 1/minute in make_settings
    for _ in range(5):
        assert client.get("/admin/events", headers=AUTH).status_code == 200


# -- create ------------------------------------------------------------------------------


def test_create_event_returns_slug_and_expiry_30_days_by_default(conn, client, runner):
    before = datetime.now(UTC)
    r = client.post("/admin/events", json={"name": "  Our Wedding  ", "drive_url": DRIVE_URL},
                    headers=AUTH)  # fmt: skip
    after = datetime.now(UTC)
    assert r.status_code == 201
    body = r.json()
    assert set(body) == {"slug", "name", "expires_at"}
    assert body["name"] == "Our Wedding"
    assert len(body["slug"]) == 16 and not body["slug"].startswith("-")
    exp = _parse(body["expires_at"])
    assert exp.tzinfo is not None and exp.utcoffset() == timedelta(0)
    assert before + timedelta(days=30) - timedelta(seconds=1) <= exp
    assert exp <= after + timedelta(days=30) + timedelta(seconds=1)
    ev = repo.get_event(conn, body["slug"])
    assert ev.name == "Our Wedding" and ev.drive_folder_id == FOLDER
    assert abs((ev.expires_at - exp).total_seconds()) < 1
    assert runner.calls == []  # create does not start the import
    assert repo.latest_import_job(conn, ev.id) is None
    assert FOLDER not in r.text and "drive" not in r.text


def test_create_event_custom_days(client):
    r = client.post(
        "/admin/events",
        json={"name": "A", "drive_url": FOLDER, "expires_in_days": 7},
        headers=AUTH,
    )
    assert r.status_code == 201
    delta = _parse(r.json()["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < delta <= timedelta(days=7)


def test_bad_drive_link_422(conn, client):
    for url in ["https://example.com/folders/abc", "not a link", "", "https://drive.google.com/x"]:
        r = client.post("/admin/events", json={"name": "A", "drive_url": url}, headers=AUTH)
        assert r.status_code == 422
        assert r.json() == {"error": "bad_drive_link"}
    assert repo.list_events(conn) == []


@pytest.mark.parametrize(
    "body",
    [
        {"drive_url": DRIVE_URL},
        {"name": "", "drive_url": DRIVE_URL},
        {"name": "   ", "drive_url": DRIVE_URL},
        {"name": "x" * 121, "drive_url": DRIVE_URL},
        {"name": "A"},
        {"name": "A", "drive_url": DRIVE_URL, "expires_in_days": 0},
        {"name": "A", "drive_url": DRIVE_URL, "expires_in_days": 366},
        {"name": "A", "drive_url": DRIVE_URL, "expires_in_days": "30"},
        {"name": "A", "drive_url": DRIVE_URL, "expires_in_days": True},
        {"name": "A", "drive_url": 5},
        {"name": "A", "drive_url": DRIVE_URL, "slug": "mine"},
        [],
    ],
)
def test_create_invalid_request_422_shape(conn, client, body):
    r = client.post("/admin/events", json=body, headers=AUTH)
    assert r.status_code == 422
    assert r.json() == {"error": "invalid_request"}
    assert repo.list_events(conn) == []


def test_create_malformed_json_422_invalid_request(client):
    r = client.post(
        "/admin/events", content=b"{nope", headers={**AUTH, "Content-Type": "application/json"}
    )
    assert r.status_code == 422 and r.json() == {"error": "invalid_request"}


def test_name_max_120_ok(client):
    r = client.post("/admin/events", json={"name": "x" * 120, "drive_url": DRIVE_URL},
                    headers=AUTH)  # fmt: skip
    assert r.status_code == 201


def test_guest_validation_errors_unchanged(make_client):
    # Guest routes keep their own shapes (no pydantic bodies there): bad slug stays not_found.
    r = make_client().get("/events/bad slug!")
    assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_create_is_atomic(conn, client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("fail after insert")

    monkeypatch.setattr(repo, "set_event_admin_fields", boom)
    r = client.post("/admin/events", json={"name": "A", "drive_url": DRIVE_URL}, headers=AUTH)
    assert r.status_code == 500
    assert repo.list_events(conn) == []  # no half-created event


def test_create_retries_slug_on_collision(conn, client, monkeypatch):
    repo.create_event(conn, "taken-slug-00001", "Old")
    seq = iter(["taken-slug-00001", "-leadingdash0001", "fresh-slug-00001"])
    monkeypatch.setattr(admin.secrets, "token_urlsafe", lambda n: next(seq))
    r = client.post("/admin/events", json={"name": "A", "drive_url": DRIVE_URL}, headers=AUTH)
    assert r.status_code == 201
    assert r.json()["slug"] == "fresh-slug-00001"
    assert repo.get_event(conn, "taken-slug-00001").name == "Old"


def test_create_gives_up_after_5_collisions(conn, client, monkeypatch):
    repo.create_event(conn, "taken-slug-00001", "Old")
    calls = []
    monkeypatch.setattr(
        admin.secrets, "token_urlsafe", lambda n: calls.append(n) or "taken-slug-00001"
    )
    r = client.post("/admin/events", json={"name": "A", "drive_url": DRIVE_URL}, headers=AUTH)
    assert r.status_code == 500 and r.json() == {"error": "internal"}
    assert calls == [12] * 5
    assert len(repo.list_events(conn)) == 1


def test_drive_link_never_logged(client, caplog):
    with caplog.at_level(logging.DEBUG):
        client.post("/admin/events", json={"name": "A", "drive_url": DRIVE_URL}, headers=AUTH)
        client.post("/admin/events", json={"name": "A", "drive_url": "https://x.com/" + FOLDER},
                    headers=AUTH)  # fmt: skip
    assert FOLDER not in caplog.text and "drive.google.com" not in caplog.text


# -- list / get --------------------------------------------------------------------------


def test_list_shows_import_progress_and_photo_counts(conn, client):
    a = _event(conn, "a", "A")
    b = _event(conn, "b", "B", folder=None, expires_in=None)
    repo.add_photo(conn, a, "events/a/orig/1", "events/a/thumb/1", [seeded_vector(1)])
    repo.add_photo(conn, a, "events/a/orig/2", "events/a/thumb/2", [])
    old = repo.start_import_job(conn, a)
    repo.update_import_job(conn, old, state="failed", error="x")
    job = repo.start_import_job(conn, a)
    repo.update_import_job(conn, job, state="running", total=10, done=4, failed=1, skipped=2)
    r = client.get("/admin/events", headers=AUTH)
    assert r.status_code == 200
    rows = {e["slug"]: e for e in r.json()}
    assert set(rows) == {"a", "b"}
    ra = rows["a"]
    assert set(ra) == {
        "slug", "name", "photo_count", "created_at", "expires_at", "ended_at", "import",
    }  # fmt: skip
    assert ra["photo_count"] == 2 and ra["name"] == "A" and ra["ended_at"] is None
    assert ra["import"] == {
        "state": "running", "total": 10, "done": 4, "failed": 1, "skipped": 2, "error": None,
    }  # fmt: skip
    assert _parse(ra["created_at"]).tzinfo is not None
    assert _parse(ra["expires_at"]) > datetime.now(UTC)
    assert rows["b"]["photo_count"] == 0 and rows["b"]["import"] is None
    assert rows["b"]["expires_at"] is None
    assert b is not None
    assert FOLDER not in r.text and "drive" not in r.text.lower()


def test_list_has_no_n_plus_1(conn, client, monkeypatch):
    for i in range(4):
        eid = _event(conn, f"e{i}")
        repo.start_import_job(conn, eid)
    calls = []
    real = repo.list_admin_events
    monkeypatch.setattr(repo, "list_admin_events", lambda *a, **k: calls.append(1) or real(*a, **k))
    for name in ("photo_count", "latest_import_job", "get_event", "list_events"):
        monkeypatch.setattr(repo, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} called"))
    r = client.get("/admin/events", headers=AUTH)
    assert r.status_code == 200 and len(r.json()) == 4
    assert calls == [1]


def test_get_one_event(conn, client):
    eid = _event(conn)
    repo.add_photo(conn, eid, "k", "t", [])
    r = client.get("/admin/events/ev", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["slug"] == "ev" and r.json()["photo_count"] == 1
    assert r.json()["import"] is None
    assert FOLDER not in r.text


def test_get_unknown_and_bad_slug_404(client):
    assert client.get("/admin/events/nope", headers=AUTH).status_code == 404
    r = client.get("/admin/events/bad%20slug", headers=AUTH)
    assert r.status_code == 404 and r.json() == {"error": "not_found"}
    assert client.get("/admin/events/" + "a" * 65, headers=AUTH).status_code == 404


# -- sync --------------------------------------------------------------------------------


def test_sync_starts_a_job_once_and_returns_409_on_a_second_call(conn, client, runner):
    eid = _event(conn)
    r = client.post("/admin/events/ev/sync", headers=AUTH)
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    assert runner.calls == [("ev", job_id)]
    job = repo.latest_import_job(conn, eid)
    assert str(job.id) == job_id and job.state == "queued"
    r2 = client.post("/admin/events/ev/sync", headers=AUTH)
    assert r2.status_code == 409 and r2.json() == {"error": "import_running"}
    assert len(runner.calls) == 1


def test_sync_marks_job_failed_and_returns_502_when_runner_raises(conn, make_client, caplog):
    eid = _event(conn)
    c = make_client(runner=FakeJobRunner(fail_with=JobStartError("could not start")))
    with caplog.at_level(logging.DEBUG):
        r = c.post("/admin/events/ev/sync", headers=AUTH)
    assert r.status_code == 502 and r.json() == {"error": "job_start_failed"}
    job = repo.latest_import_job(conn, eid)
    assert job.state == "failed" and job.error == "Could not start the import."
    assert job.finished_at is not None
    # failed job does not block a retry
    c2 = make_client(runner=FakeJobRunner())
    assert c2.post("/admin/events/ev/sync", headers=AUTH).status_code == 202


def test_sync_runner_unexpected_error_also_502(conn, make_client):
    _event(conn)
    c = make_client(runner=FakeJobRunner(fail_with=RuntimeError("token=abc")))
    r = c.post("/admin/events/ev/sync", headers=AUTH)
    assert r.status_code == 502 and "token" not in r.text


def test_sync_unknown_event_404(client, runner):
    assert client.post("/admin/events/nope/sync", headers=AUTH).status_code == 404
    assert client.post("/admin/events/bad.slug/sync", headers=AUTH).status_code == 404
    assert runner.calls == []


def test_sync_ended_or_expired_410(conn, client, runner):
    _event(conn, "old", expires_in=timedelta(seconds=-1))
    eid = _event(conn, "gone")
    repo.mark_ended(conn, eid, datetime.now(UTC))
    for slug in ("old", "gone"):
        r = client.post(f"/admin/events/{slug}/sync", headers=AUTH)
        assert r.status_code == 410 and r.json() == {"error": "expired"}
    assert runner.calls == []


def test_sync_no_drive_folder_409(conn, client, runner):
    _event(conn, folder=None)
    r = client.post("/admin/events/ev/sync", headers=AUTH)
    assert r.status_code == 409 and r.json() == {"error": "no_drive_folder"}
    assert runner.calls == []


def test_sync_without_runner_503(conn, make_client):
    eid = _event(conn)
    r = make_client(runner=None).post("/admin/events/ev/sync", headers=AUTH)
    assert r.status_code == 503 and r.json() == {"error": "job_runner_not_configured"}
    assert repo.latest_import_job(conn, eid) is None


# -- extend ------------------------------------------------------------------------------


def test_extend_moves_expires_at(conn, client):
    eid = _event(conn, expires_in=timedelta(days=2))
    before = repo.get_event(conn, "ev").expires_at
    r = client.post("/admin/events/ev/extend", json={"days": 5}, headers=AUTH)
    assert r.status_code == 200
    new = _parse(r.json()["expires_at"])
    assert set(r.json()) == {"expires_at"}
    assert abs((new - (before + timedelta(days=5))).total_seconds()) < 1
    assert abs((repo.get_event(conn, "ev").expires_at - new).total_seconds()) < 1
    assert eid


def test_extend_unknown_404_and_ended_410(conn, client):
    assert client.post("/admin/events/nope/extend", json={"days": 1}, headers=AUTH).status_code \
        == 404  # fmt: skip
    eid = _event(conn)
    repo.mark_ended(conn, eid, datetime.now(UTC))
    r = client.post("/admin/events/ev/extend", json={"days": 1}, headers=AUTH)
    assert r.status_code == 410 and r.json() == {"error": "expired"}


@pytest.mark.parametrize("body", [{"days": 0}, {"days": 366}, {"days": "3"}, {}, {"days": 1.5}])
def test_extend_bounds_422(conn, client, body):
    _event(conn)
    before = repo.get_event(conn, "ev").expires_at
    r = client.post("/admin/events/ev/extend", json=body, headers=AUTH)
    assert r.status_code == 422 and r.json() == {"error": "invalid_request"}
    assert repo.get_event(conn, "ev").expires_at == before


def test_extend_bounds_inclusive(conn, client):
    _event(conn)
    for days in (1, 365):
        assert client.post("/admin/events/ev/extend", json={"days": days},
                           headers=AUTH).status_code == 200  # fmt: skip


# -- delete ------------------------------------------------------------------------------


def test_delete_removes_rows_and_r2_prefix(conn, client, storage):
    eid = _event(conn)
    other = _event(conn, "ev2")
    repo.add_photo(conn, eid, "events/ev/orig/a", "events/ev/thumb/a", [seeded_vector(1)])
    storage.put("events/ev/orig/a", b"x", "image/jpeg")
    storage.put("events/ev2/orig/a", b"x", "image/jpeg")
    r = client.delete("/admin/events/ev", headers=AUTH)
    assert r.status_code == 204 and r.content == b""
    assert repo.get_event(conn, "ev") is None
    assert conn.execute("SELECT count(*) FROM photos WHERE event_id = %s", (eid,)).fetchone()[0] \
        == 0  # fmt: skip
    assert storage.deleted[0] == "events/ev/"
    assert set(storage.deleted) == {"events/ev/"}
    assert list(storage.objects) == ["events/ev2/orig/a"]
    assert repo.get_event(conn, "ev2").id == other


def test_delete_order_r2_first_then_rows(conn, pool, runner, monkeypatch):
    _event(conn)
    order = []
    st = RecordingStorage(log=order)
    real = repo.delete_event
    monkeypatch.setattr(repo, "delete_event", lambda c, s: order.append(("db", s)) or real(c, s))
    c = TestClient(create_app(make_settings(), FakeEngine({}), pool, storage=st, runner=runner))
    assert c.delete("/admin/events/ev", headers=AUTH).status_code == 204
    assert order[:2] == [("r2", "events/ev/"), ("db", "ev")]


def test_delete_r2_failure_keeps_rows_502(conn, pool, runner, caplog):
    eid = _event(conn)
    repo.add_photo(conn, eid, "events/ev/orig/a", "events/ev/thumb/a", [])
    st = RecordingStorage(fail=True)
    c = TestClient(create_app(make_settings(), FakeEngine({}), pool, storage=st, runner=runner))
    with caplog.at_level(logging.DEBUG):
        r = c.delete("/admin/events/ev", headers=AUTH)
    assert r.status_code == 502 and r.json() == {"error": "storage_delete_failed"}
    assert repo.get_event(conn, "ev") is not None
    assert repo.photo_count(conn, eid) == 1
    assert "AKIASECRET" not in caplog.text and "AKIASECRET" not in r.text
    assert "RuntimeError" in caplog.text


def test_delete_fails_running_import_job(conn, pool, runner, monkeypatch):
    eid = _event(conn)
    job = repo.start_import_job(conn, eid)
    repo.update_import_job(conn, job, state="running", started_at=datetime.now(UTC))
    seen = {}

    class Spy(RecordingStorage):
        def delete_prefix(self, prefix):
            seen["state"] = repo.latest_import_job(conn, eid).state
            super().delete_prefix(prefix)

    c = TestClient(create_app(make_settings(), FakeEngine({}), pool, storage=Spy(), runner=runner))
    assert c.delete("/admin/events/ev", headers=AUTH).status_code == 204
    assert seen["state"] == "failed"  # failed before R2 deletion starts


def test_delete_unknown_404(client, storage):
    assert client.delete("/admin/events/nope", headers=AUTH).status_code == 404
    assert client.delete("/admin/events/a.b", headers=AUTH).status_code == 404
    assert storage.deleted == []


def test_delete_without_storage_503(conn, make_client):
    _event(conn)
    r = make_client(storage=None).delete("/admin/events/ev", headers=AUTH)
    assert r.status_code == 503 and r.json() == {"error": "storage_not_configured"}
    assert repo.get_event(conn, "ev") is not None


# -- job runners -------------------------------------------------------------------------


def test_fake_job_runner_records_and_can_fail():
    f = FakeJobRunner()
    f.run_import("ev", "j1")
    assert f.calls == [("ev", "j1")]
    err = FakeJobRunner(fail_with=JobStartError("x"))
    with pytest.raises(JobStartError):
        err.run_import("ev", "j2")
    assert err.calls == [("ev", "j2")]


def test_cloud_run_job_runner_posts_overrides_and_bearer_token_to_the_run_endpoint():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"name": "operations/x"})

    r = CloudRunJobRunner(JOB_NAME, token_provider=lambda: "tok-123",
                          transport=httpx.MockTransport(handler))  # fmt: skip
    r.run_import("ev", "11111111-1111-1111-1111-111111111111")
    (req,) = seen
    assert req.method == "POST"
    assert str(req.url) == f"https://run.googleapis.com/v2/{JOB_NAME}:run"
    assert req.headers["authorization"] == "Bearer tok-123"
    assert req.headers["content-type"] == "application/json"
    assert json.loads(req.content) == {
        "overrides": {
            "containerOverrides": [
                {"args": ["import-drive", "ev", "--job-id", "11111111-1111-1111-1111-111111111111"]}
            ]
        }
    }


def test_cloud_run_job_runner_dash_slug_uses_end_of_options():
    seen = []
    t = httpx.MockTransport(lambda req: seen.append(req) or httpx.Response(200, json={}))
    CloudRunJobRunner(JOB_NAME, token_provider=lambda: "t", transport=t).run_import("-ab", "j")
    args = json.loads(seen[0].content)["overrides"]["containerOverrides"][0]["args"]
    assert args == ["import-drive", "--job-id", "j", "--", "-ab"]
    from spotme.cli import build_parser

    ns = build_parser().parse_args(args)
    assert ns.slug == "-ab" and ns.job_id == "j"


@pytest.mark.parametrize(
    "name",
    [
        "",
        "projects/p/locations/l/jobs/",
        "projects/P/locations/l/jobs/j",
        "projects/p/locations/l/jobs/j/../x",
        "https://evil/projects/p/locations/l/jobs/j",
        "projects/p/locations/l/jobs/j?x=1",
        "projects/p/locations/l/jobs/j\n",
    ],
)
def test_cloud_run_job_runner_validates_job_name(name):
    with pytest.raises(ValueError):
        CloudRunJobRunner(name, token_provider=lambda: "t")


@pytest.mark.parametrize("status", [301, 400, 401, 403, 404, 429, 500, 503])
def test_cloud_run_job_runner_non_2xx_raises_without_leaking(status):
    def handler(request):
        return httpx.Response(
            status, text="LEAKY BODY tok-123", headers={"Location": "https://x/?tok=tok-123"}
        )

    r = CloudRunJobRunner(JOB_NAME, token_provider=lambda: "tok-123",
                          transport=httpx.MockTransport(handler))  # fmt: skip
    with pytest.raises(JobStartError) as ei:
        r.run_import("ev", "j")
    msg = str(ei.value)
    assert "LEAKY" not in msg and "tok-123" not in msg and "googleapis" not in msg
    assert ei.value.__cause__ is None and ei.value.__suppress_context__


def test_cloud_run_job_runner_transport_error_raises_job_start_error():
    def handler(request):
        raise httpx.ConnectError("conn refused tok-123")

    r = CloudRunJobRunner(JOB_NAME, token_provider=lambda: "tok-123",
                          transport=httpx.MockTransport(handler))  # fmt: skip
    with pytest.raises(JobStartError) as ei:
        r.run_import("ev", "j")
    assert "tok-123" not in str(ei.value) and ei.value.__cause__ is None


def test_cloud_run_job_runner_token_error_raises_job_start_error():
    def bad_token():
        raise RuntimeError("metadata down secret")

    r = CloudRunJobRunner(JOB_NAME, token_provider=bad_token,
                          transport=httpx.MockTransport(lambda q: httpx.Response(200)))  # fmt: skip
    with pytest.raises(JobStartError) as ei:
        r.run_import("ev", "j")
    assert "secret" not in str(ei.value)


def test_cloud_run_job_runner_uses_explicit_timeout_and_no_redirects(monkeypatch):
    made = {}
    real = httpx.Client

    def spy(*a, **k):
        made.update(k)
        return real(*a, **k)

    monkeypatch.setattr(jobs.httpx, "Client", spy)
    t = httpx.MockTransport(lambda q: httpx.Response(200, json={}))
    CloudRunJobRunner(JOB_NAME, token_provider=lambda: "t", transport=t).run_import("ev", "j")
    assert made["follow_redirects"] is False
    assert isinstance(made["timeout"], httpx.Timeout | float | int)


def _metadata_transport(seen, expires_in=3600, status=200, body=None):
    def handler(request):
        seen.append(request)
        if request.url.host == "metadata.google.internal":
            if status != 200:
                return httpx.Response(status, text="LEAK")
            return httpx.Response(
                200,
                json=body
                if body is not None
                else {
                    "access_token": f"tok-{len(seen)}",
                    "expires_in": expires_in,
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(200, json={})

    return httpx.MockTransport(handler)


def test_metadata_token_provider_request_shape_and_caching():
    seen = []
    clock = [1000.0]
    p = MetadataTokenProvider(transport=_metadata_transport(seen), clock=lambda: clock[0])
    assert p() == "tok-1"
    (req,) = seen
    assert str(req.url) == (
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
    )
    assert req.headers["metadata-flavor"] == "Google"
    clock[0] += 3600 - 61
    assert p() == "tok-1" and len(seen) == 1  # cached until 60 s before expiry
    clock[0] += 2
    assert p() == "tok-2" and len(seen) == 2


def test_metadata_token_provider_errors_are_job_start_errors():
    for kw in (
        {"status": 500},
        {"body": {"nope": 1}},
        {"body": {"access_token": "", "expires_in": 10}},
        {"body": {"access_token": "t", "expires_in": "x"}},
    ):
        p = MetadataTokenProvider(transport=_metadata_transport([], **kw))
        with pytest.raises(JobStartError) as ei:
            p()
        assert "LEAK" not in str(ei.value)


def test_cloud_run_job_runner_default_token_provider_uses_metadata():
    seen = []
    r = CloudRunJobRunner(JOB_NAME, transport=_metadata_transport(seen))
    r.run_import("ev", "j")
    r.run_import("ev", "j2")
    hosts = [q.url.host for q in seen]
    assert hosts == ["metadata.google.internal", "run.googleapis.com", "run.googleapis.com"]
    assert seen[1].headers["authorization"] == "Bearer tok-1"


def test_job_runner_repr_has_no_token():
    r = CloudRunJobRunner(JOB_NAME, token_provider=lambda: "tok-123")
    assert "tok-123" not in repr(r)


# -- fix round 1: secret strength, slug-only retry ---------------------------------------

SECRET_31 = "a" * 31
SECRET_32 = "b" * 32


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_31_char_secret_disables_admin_even_with_correct_header(
    conn, make_client, method, path, body
):
    _event(conn)
    c = make_client(admin_secret=SECRET_31)
    r = c.request(method, path, json=body, headers={"X-Admin-Secret": SECRET_31})
    assert r.status_code == 404 and r.json() == {"error": "not_found"}
    assert repo.get_event(conn, "ev") is not None


def test_31_char_secret_404_for_unknown_admin_paths(make_client):
    c = make_client(admin_secret=SECRET_31)
    r = c.request("PUT", "/admin/events", headers={"X-Admin-Secret": SECRET_31})
    assert r.status_code == 404


def test_32_char_secret_works(conn, make_client):
    _event(conn)
    c = make_client(admin_secret=SECRET_32)
    assert c.get("/admin/events", headers={"X-Admin-Secret": SECRET_32}).status_code == 200
    assert c.get("/admin/events", headers={"X-Admin-Secret": SECRET_31}).status_code == 401


def test_admin_enabled_is_the_shared_predicate(make_client, monkeypatch):
    monkeypatch.setattr(admin, "admin_enabled", lambda s: False)
    r = make_client().get("/admin/events", headers=AUTH)
    assert r.status_code == 404


def test_short_secret_warning_logged_once_without_secret(make_client, caplog):
    with caplog.at_level(logging.DEBUG, logger="spotme"):
        c = make_client(admin_secret=SECRET_31)
        c.get("/admin/events", headers={"X-Admin-Secret": SECRET_31})
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert msgs == ["ADMIN_SECRET is shorter than 32 characters; admin API disabled"]
    assert SECRET_31 not in caplog.text and "aaaa" not in caplog.text


def test_no_warning_when_unset_or_strong(make_client, caplog):
    with caplog.at_level(logging.DEBUG, logger="spotme"):
        make_client(admin_secret="")
        make_client(admin_secret=SECRET_32)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_create_does_not_retry_non_slug_unique_violation(conn, client, monkeypatch):
    import psycopg.errors

    calls = []

    class FakeDiag:
        constraint_name = "some_other_key"

    class OtherUnique(psycopg.errors.UniqueViolation):
        @property
        def diag(self):
            return FakeDiag()

    def boom(*a, **k):
        calls.append(1)
        raise OtherUnique("duplicate key")

    monkeypatch.setattr(repo, "create_event_admin", boom)
    r = client.post("/admin/events", json={"name": "A", "drive_url": DRIVE_URL}, headers=AUTH)
    assert r.status_code == 500 and r.json() == {"error": "internal"}
    assert calls == [1]  # not retried


def test_slug_unique_violation_has_expected_constraint_name(conn):
    import psycopg.errors

    repo.create_event(conn, "dup", "A")
    with pytest.raises(psycopg.errors.UniqueViolation) as ei:
        repo.create_event(conn, "dup", "B")
    assert ei.value.diag.constraint_name == admin.SLUG_CONSTRAINT

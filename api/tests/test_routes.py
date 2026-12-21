import io
import tempfile
from unittest import mock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from spotme import repo
from spotme.config import Settings
from spotme.engine import FaceEmbedding, FakeEngine, seeded_vector
from spotme.main import create_app

BASE = "https://cdn.example.com/"
ORIGIN = "https://app.example.com"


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
        public_base_url=BASE,
    )
    d.update(kw)
    return Settings(**d)


def jpeg(size=(64, 48), fmt="JPEG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (120, 80, 60)).save(buf, fmt)
    return buf.getvalue()


def face(seed: int, area: float = 100.0) -> FaceEmbedding:
    return FaceEmbedding(seeded_vector(seed), area)


def upload(client, slug="ev", data=None, ctype="image/jpeg", headers=None):
    data = jpeg() if data is None else data
    return client.post(
        f"/events/{slug}/find-me", files={"file": ("s.jpg", data, ctype)}, headers=headers
    )


@pytest.fixture
def event_id(conn):
    return repo.create_event(conn, "ev", "My Event")


@pytest.fixture
def make_client(pool):
    def _make(engine=None, **settings_kw):
        engine = engine or FakeEngine({(64, 48): [face(1)]})
        app = create_app(make_settings(**settings_kw), engine, pool)
        return TestClient(app)

    return _make


def test_find_me_returns_photos(conn, event_id, make_client):
    pid = repo.add_photo(conn, event_id, "ev/a.jpg", "ev/thumb/a.jpg", [seeded_vector(1)])
    repo.add_photo(conn, event_id, "ev/b.jpg", "ev/thumb/b.jpg", [seeded_vector(2)])
    r = upload(make_client())
    assert r.status_code == 200
    assert r.json() == {
        "photos": [
            {
                "id": str(pid),
                "url": "https://cdn.example.com/ev/a.jpg",
                "thumb_url": "https://cdn.example.com/ev/thumb/a.jpg",
            }
        ]
    }


def test_no_face_returns_422_no_face(event_id, make_client):
    r = upload(make_client(FakeEngine({})))
    assert r.status_code == 422
    assert r.json() == {"error": "no_face"}


def test_largest_face_is_used(conn, event_id, make_client):
    p1 = repo.add_photo(conn, event_id, "k1", "t1", [seeded_vector(1)])
    repo.add_photo(conn, event_id, "k2", "t2", [seeded_vector(2)])
    engine = FakeEngine({(64, 48): [face(2, area=10), face(1, area=900)]})
    r = upload(make_client(engine))
    assert [p["id"] for p in r.json()["photos"]] == [str(p1)]


def test_zero_matches_returns_empty_photos_200(conn, event_id, make_client):
    repo.add_photo(conn, event_id, "k2", "t2", [seeded_vector(2)])
    r = upload(make_client())
    assert r.status_code == 200
    assert r.json() == {"photos": []}


def test_search_is_scoped_to_event(conn, event_id, make_client):
    other = repo.create_event(conn, "other", "Other")
    repo.add_photo(conn, other, "ok", "ot", [seeded_vector(1)])
    assert upload(make_client()).json() == {"photos": []}


def test_bad_type_400(event_id, make_client):
    r = upload(make_client(), data=b"hello", ctype="text/plain")
    assert r.status_code == 400
    assert r.json() == {"error": "bad_type"}


def test_corrupt_400(event_id, make_client):
    r = upload(make_client(), data=b"\xff\xd8\xff garbage", ctype="image/jpeg")
    assert r.status_code == 400
    assert r.json() == {"error": "corrupt"}


def test_missing_file_400(event_id, make_client):
    r = make_client().post("/events/ev/find-me", files={"other": ("x", b"1", "text/plain")})
    assert r.status_code == 400
    assert r.json() == {"error": "corrupt"}


def test_too_large_400(event_id, make_client):
    r = upload(make_client(), data=b"\0" * (10 * 1024 * 1024 + 1))
    assert r.status_code == 400
    assert r.json() == {"error": "too_large"}


def test_too_large_rejected_by_content_length_before_reading(event_id, make_client):
    engine = FakeEngine({(64, 48): [face(1)]})
    r = make_client(engine).post(
        "/events/ev/find-me",
        content=b"x",
        headers={"content-type": "multipart/form-data; boundary=x", "content-length": "99999999"},
    )
    assert r.status_code == 400
    assert r.json() == {"error": "too_large"}
    assert engine.calls == 0


def test_unknown_event_404(event_id, make_client):
    r = upload(make_client(), slug="nope")
    assert r.status_code == 404
    assert r.json() == {"error": "not_found"}


class _ExplodingPool:
    def connection(self, *a, **kw):
        raise AssertionError("pool touched for an invalid slug")


def test_bad_slug_404():
    engine = FakeEngine({(64, 48): [face(1)]})
    client = TestClient(create_app(make_settings(), engine, _ExplodingPool()))
    for path in ("a.b", "a" * 65, "sp%20ace"):
        r = client.post(f"/events/{path}/find-me", files={"file": ("s.jpg", jpeg(), "image/jpeg")})
        assert (r.status_code, r.json()) == (404, {"error": "not_found"})
        r = client.get(f"/events/{path}")
        assert (r.status_code, r.json()) == (404, {"error": "not_found"})
    assert engine.calls == 0


def test_get_event(event_id, make_client):
    r = make_client().get("/events/ev")
    assert r.status_code == 200
    assert r.json() == {"slug": "ev", "name": "My Event", "expires_at": None}
    r = make_client().get("/events/missing")
    assert (r.status_code, r.json()) == (404, {"error": "not_found"})


def test_engine_not_ready_returns_503_with_retry_after(event_id, make_client):
    engine = FakeEngine({(64, 48): [face(1)]}, ready=False)
    r = upload(make_client(engine))
    assert r.status_code == 503
    assert r.headers["Retry-After"] == "5"
    assert r.json() == {"error": "unavailable"}
    assert engine.calls == 0


def test_health_ok(make_client):
    r = make_client().get("/health")
    assert (r.status_code, r.json()) == (200, {"status": "ok"})


def test_health_fails_when_engine_not_ready(make_client):
    r = make_client(FakeEngine({}, ready=False)).get("/health")
    assert r.status_code == 503
    assert r.json() == {"error": "unavailable"}


def test_health_fails_when_db_down(make_client, pool):
    client = make_client()
    pool.close()
    r = client.get("/health")
    assert r.status_code == 503


def test_rate_limit_429_after_limit(event_id, make_client):
    client = make_client(rate_limit="2/minute")
    assert upload(client).status_code == 200
    assert upload(client).status_code == 200
    r = upload(client)
    assert r.status_code == 429
    assert r.json() == {"error": "rate_limited"}


def test_rate_limit_ignores_forwarded_for_by_default(event_id, make_client):
    client = make_client(rate_limit="1/minute")
    assert upload(client, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert upload(client, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429


def test_rate_limit_xff_rightmost_hop_when_trusted(event_id, make_client):
    client = make_client(rate_limit="1/minute", trust_proxy=True)
    # real client (appended by the proxy) is the rightmost entry
    assert upload(client, headers={"X-Forwarded-For": "1.1.1.1, 9.9.9.9"}).status_code == 200
    # spoofing the left side does not reset the limit
    assert upload(client, headers={"X-Forwarded-For": "2.2.2.2, 9.9.9.9"}).status_code == 429
    # a different real client is separate
    assert upload(client, headers={"X-Forwarded-For": "2.2.2.2, 8.8.8.8"}).status_code == 200


def test_rate_limit_xff_hops_2(event_id, make_client):
    client = make_client(rate_limit="1/minute", trust_proxy=True, trust_proxy_hops=2)
    assert (
        upload(client, headers={"X-Forwarded-For": "5.5.5.5, 1.1.1.1, 9.9.9.9"}).status_code == 200
    )
    assert (
        upload(client, headers={"X-Forwarded-For": "6.6.6.6, 1.1.1.1, 7.7.7.7"}).status_code == 429
    )


def test_rate_limit_xff_shorter_than_hops_falls_back_to_socket(event_id, make_client):
    client = make_client(rate_limit="1/minute", trust_proxy=True, trust_proxy_hops=3)
    assert upload(client, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert upload(client, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429
    assert upload(client).status_code == 429


def test_cors_only_allowed_origin(make_client):
    client = make_client()
    ok = client.get("/health", headers={"Origin": ORIGIN})
    assert ok.headers["access-control-allow-origin"] == ORIGIN
    bad = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in bad.headers
    pre = client.options(
        "/events/ev/find-me",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in pre.headers
    pre = client.options(
        "/events/ev/find-me",
        headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"},
    )
    assert pre.headers["access-control-allow-origin"] == ORIGIN


def test_unexpected_error_is_500_internal_without_details(event_id, make_client, caplog):
    def boom(img):
        raise RuntimeError("secret detail")

    client = TestClient(
        create_app(make_settings(), FakeEngine(boom), make_client().app.state.pool),
        raise_server_exceptions=True,  # nothing may propagate out of the app
    )
    with caplog.at_level("DEBUG"):
        r = upload(client, headers={"Origin": ORIGIN})
    assert r.status_code == 500
    assert r.json() == {"error": "internal"}
    assert r.headers["access-control-allow-origin"] == ORIGIN
    assert "secret" not in r.text
    assert "secret detail" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_retry_after_exposed_to_browsers(make_client):
    r = make_client(FakeEngine({}, ready=False)).get("/health", headers={"Origin": ORIGIN})
    assert r.status_code == 503
    assert "retry-after" in r.headers["access-control-expose-headers"].lower()


def test_selfie_bytes_not_written_to_disk(conn, event_id, make_client):
    pid = repo.add_photo(conn, event_id, "k1", "t1", [seeded_vector(1)])
    # Noise PNG > 1 MB (Starlette's default spool size) so a default parser would roll to disk.
    noise = np.random.default_rng(0).integers(0, 256, (800, 800, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(noise).save(buf, "PNG")
    big = buf.getvalue()
    assert len(big) > 1024 * 1024
    engine = FakeEngine({(800, 800): [face(1)]})
    client = make_client(engine)
    assert upload(client, data=big, ctype="image/png").status_code == 200  # warm-up imports

    spooled = []
    real = tempfile.SpooledTemporaryFile

    def tracking(*a, **kw):
        f = real(*a, **kw)
        spooled.append(f)
        return f

    def forbidden(*a, **kw):
        raise AssertionError("disk write attempted")

    with (
        mock.patch("builtins.open", side_effect=forbidden),
        mock.patch("tempfile.TemporaryFile", side_effect=forbidden),
        mock.patch("tempfile.NamedTemporaryFile", side_effect=forbidden),
        mock.patch("tempfile.mkstemp", side_effect=forbidden),
        mock.patch("tempfile.mkdtemp", side_effect=forbidden),
        mock.patch("starlette.formparsers.SpooledTemporaryFile", tracking),
    ):
        r = upload(client, data=big, ctype="image/png")
    assert r.status_code == 200
    assert [p["id"] for p in r.json()["photos"]] == [str(pid)]
    assert spooled, "multipart parser did not use SpooledTemporaryFile (test would be vacuous)"
    assert not any(f._rolled for f in spooled)


def test_selfie_pixel_cap_applies_to_find_me(event_id, make_client, monkeypatch):
    from spotme import routes

    monkeypatch.setattr(routes, "SELFIE_MAX_PIXELS", 100)
    r = upload(make_client())
    assert r.status_code == 400
    assert r.json() == {"error": "corrupt"}

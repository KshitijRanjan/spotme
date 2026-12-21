import httpx
import pytest

from spotme.config import Settings, get_settings
from spotme.drive import DriveClient, DriveError, DriveFile, parse_folder_id

FID = "1AbCdEfGhIjKlMnOp"
SUB = "2SubFolderIdXyz123"
KEY = "AIzaSECRETKEYVALUE12345"
FOLDER = "application/vnd.google-apps.folder"


def mk(handler, **kw):
    sleeps: list[float] = []
    client = DriveClient(KEY, transport=httpx.MockTransport(handler), sleep=sleeps.append, **kw)
    return client, sleeps


def jr(data, status=200, headers=None):
    return httpx.Response(status, json=data, headers=headers)


def err403(reason):
    return jr({"error": {"errors": [{"reason": reason}]}}, 403)


def listing(handler_pages):
    """handler for root-meta + list calls; handler_pages(request)->Response for list calls."""

    def h(req: httpx.Request):
        if req.url.path.endswith(f"/files/{FID}") and "alt" not in req.url.params:
            return jr({"id": FID, "mimeType": FOLDER})
        return handler_pages(req)

    return h


@pytest.mark.parametrize(
    "url",
    [
        f"https://drive.google.com/drive/folders/{FID}",
        f"https://drive.google.com/drive/folders/{FID}?usp=sharing",
        f"https://drive.google.com/drive/folders/{FID}/?usp=sharing&resourcekey=0-abc",
        f"  https://drive.google.com/drive/folders/{FID}/  ",
        f"https://drive.google.com/drive/u/0/folders/{FID}",
        f"https://drive.google.com/drive/mobile/folders/{FID}",
        f"https://drive.google.com/open?id={FID}",
        f"https://drive.google.com/folderview?id={FID}&usp=sharing",
        FID,
        f" {FID} ",
    ],
)
def test_parse_folder_id_accepts_common_link_shapes(url):
    assert parse_folder_id(url) == FID


@pytest.mark.parametrize(
    "url",
    [
        f"https://drive.google.com/file/d/{FID}/view",
        f"https://docs.google.com/drive/folders/{FID}",
        f"https://evil.example.com/drive/folders/{FID}",
        f"https://drive.google.com.evil.com/drive/folders/{FID}",
        "",
        "   ",
        "short",
        "https://drive.google.com/drive/folders/",
        "https://drive.google.com/drive/folders/bad id!!",
        "not a link at all",
    ],
)
def test_parse_folder_id_rejects_file_links_and_junk(url):
    with pytest.raises(ValueError, match="not a drive folder link"):
        parse_folder_id(url)


def test_list_images_follows_pagination_across_3_pages():
    seen = []

    def pages(req):
        tok = req.url.params.get("pageToken")
        seen.append((tok, req.url.params["pageSize"], req.url.params["supportsAllDrives"]))
        n = {None: 1, "t1": 2, "t2": 3}[tok]
        body = {
            "files": [
                {
                    "id": f"img{n}XXXXXXXXXX",
                    "name": f"{n}.jpg",
                    "mimeType": "image/jpeg",
                    "size": "123",
                }
            ]
        }
        if n < 3:
            body["nextPageToken"] = f"t{n}"
        return jr(body)

    client, _ = mk(listing(pages))
    out = list(client.list_images(FID))
    assert [f.name for f in out] == ["1.jpg", "2.jpg", "3.jpg"]
    assert out[0] == DriveFile(id="img1XXXXXXXXXX", name="1.jpg", mime="image/jpeg", size=123)
    assert [s[0] for s in seen] == [None, "t1", "t2"]
    assert all(s[1] == "1000" and s[2] == "true" for s in seen)


def test_list_images_recurses_into_subfolders_and_ignores_cycles():
    def pages(req):
        q = req.url.params["q"]
        if f"'{FID}' in parents" in q:
            assert "trashed=false" in q
            return jr(
                {
                    "files": [
                        {"id": SUB, "name": "sub", "mimeType": FOLDER},
                        {"id": "a" * 12, "name": "a.png", "mimeType": "image/png", "size": "5"},
                    ]
                }
            )
        if f"'{SUB}' in parents" in q:
            return jr(
                {
                    "files": [
                        {"id": FID, "name": "loop", "mimeType": FOLDER},  # cycle back to root
                        {"id": SUB, "name": "self", "mimeType": FOLDER},
                        {"id": "b" * 12, "name": "b.heic", "mimeType": "image/heic"},
                    ]
                }
            )
        raise AssertionError(q)

    client, _ = mk(listing(pages))
    out = list(client.list_images(FID))
    assert sorted(f.name for f in out) == ["a.png", "b.heic"]
    assert [f for f in out if f.name == "b.heic"][0].size is None


def test_list_images_skips_docs_shortcuts_and_videos():
    def pages(req):
        return jr(
            {
                "files": [
                    {
                        "id": "d" * 12,
                        "name": "doc",
                        "mimeType": "application/vnd.google-apps.document",
                    },
                    {
                        "id": "s" * 12,
                        "name": "sc",
                        "mimeType": "application/vnd.google-apps.shortcut",
                        "shortcutDetails": {"targetId": SUB, "targetMimeType": FOLDER},
                    },
                    {"id": "v" * 12, "name": "v.mp4", "mimeType": "video/mp4"},
                    {"id": "g" * 12, "name": "g.gif", "mimeType": "image/gif"},
                    {"id": "w" * 12, "name": "w.webp", "mimeType": "image/webp", "size": "9"},
                    {"id": "h" * 12, "name": "h.heif", "mimeType": "image/heif", "size": "9"},
                ]
            }
        )

    client, _ = mk(listing(pages))
    assert [f.name for f in client.list_images(FID)] == ["w.webp", "h.heif"]


def test_list_images_requests_expected_fields():
    captured = []

    def pages(req):
        captured.append(req)
        return jr({"files": []})

    client, _ = mk(listing(pages))
    list(client.list_images(FID))
    p = captured[0].url.params
    assert p["fields"] == "nextPageToken,files(id,name,mimeType,size,shortcutDetails)"
    assert p["includeItemsFromAllDrives"] == "true"
    assert p["key"] == KEY


def test_root_folder_404_raises_not_found_and_403_not_shared():
    for status, code in [(404, "not_found"), (403, "not_shared"), (401, "not_shared")]:
        client, _ = mk(lambda req, s=status: jr({"error": {}}, s))
        with pytest.raises(DriveError) as ei:
            list(client.list_images(FID))
        assert ei.value.code == code


def test_root_that_is_not_a_folder_is_not_found():
    client, _ = mk(lambda req: jr({"id": FID, "mimeType": "image/jpeg"}))
    with pytest.raises(DriveError) as ei:
        list(client.list_images(FID))
    assert ei.value.code == "not_found"


def test_subfolder_errors_are_skipped_and_recorded():
    def pages(req):
        q = req.url.params["q"]
        if f"'{FID}' in parents" in q:
            return jr(
                {
                    "files": [
                        {"id": SUB, "name": "sub", "mimeType": FOLDER},
                        {"id": "a" * 12, "name": "a.jpg", "mimeType": "image/jpeg"},
                    ]
                }
            )
        return jr({"error": {}}, 404)

    client, _ = mk(listing(pages))
    assert [f.name for f in client.list_images(FID)] == ["a.jpg"]
    assert client.skipped_folders == [SUB]
    list(client.list_images(FID))
    assert client.skipped_folders == [SUB]  # reset per call, not accumulated


@pytest.mark.parametrize("bad", ["", "short", "has space 12345", "a'b' or '1'='1xx", "x" * 5])
def test_invalid_ids_rejected(bad):
    client, _ = mk(lambda req: jr({}))
    with pytest.raises(ValueError):
        list(client.list_images(bad))
    with pytest.raises(ValueError):
        client.download(bad)


def test_rate_limit_is_retried_then_succeeds():
    calls = {"n": 0}

    def h(req):
        if req.url.path.endswith(f"/files/{FID}"):
            return jr({"id": FID, "mimeType": FOLDER})
        calls["n"] += 1
        if calls["n"] < 3:
            return err403("rateLimitExceeded") if calls["n"] == 1 else jr({}, 429)
        return jr({"files": []})

    client, sleeps = mk(h)
    assert list(client.list_images(FID)) == []
    assert sleeps == [1, 2]


def test_rate_limit_forever_raises_quota_after_5_tries():
    calls = {"n": 0}

    def h(req):
        calls["n"] += 1
        return jr({}, 429)

    client, sleeps = mk(h)
    with pytest.raises(DriveError) as ei:
        list(client.list_images(FID))
    assert ei.value.code == "quota"
    assert calls["n"] == 5
    assert sleeps == [1, 2, 4, 8]


def test_server_errors_exhaust_to_download_failed():
    client, sleeps = mk(lambda req: jr({}, 503))
    with pytest.raises(DriveError) as ei:
        client.download(FID)
    assert ei.value.code == "download_failed"
    assert len(sleeps) == 4


def test_daily_limit_is_not_retried_and_maps_to_quota():
    calls = {"n": 0}

    def h(req):
        calls["n"] += 1
        return err403("dailyLimitExceeded")

    client, sleeps = mk(h)
    with pytest.raises(DriveError) as ei:
        client.download(FID)
    assert ei.value.code == "quota"
    assert calls["n"] == 1 and sleeps == []


def test_retry_after_header_honoured_and_capped():
    seq = iter(
        [
            jr({}, 429, {"Retry-After": "7"}),
            jr({}, 429, {"Retry-After": "9999"}),
            httpx.Response(200, content=b"ok"),
        ]
    )
    client, sleeps = mk(lambda req: next(seq))
    assert client.download(FID) == b"ok"
    assert sleeps == [7, 60]


def test_transport_error_is_retried_then_download_failed():
    calls = {"n": 0}

    def h(req):
        calls["n"] += 1
        raise httpx.ConnectError("boom")

    client, sleeps = mk(h)
    with pytest.raises(DriveError) as ei:
        client.download(FID)
    assert ei.value.code == "download_failed"
    assert calls["n"] == 5 and len(sleeps) == 4

    seq = {"n": 0}

    def h2(req):
        seq["n"] += 1
        if seq["n"] == 1:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, content=b"data")

    client, sleeps = mk(h2)
    assert client.download(FID) == b"data"
    assert sleeps == [1]


def test_download_returns_bytes_and_uses_alt_media():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, content=b"\xff\xd8jpeg")

    client, _ = mk(h)
    assert client.download(FID) == b"\xff\xd8jpeg"
    p = seen[0].url.params
    assert p["alt"] == "media" and p["supportsAllDrives"] == "true" and p["key"] == KEY


def test_download_enforces_the_byte_cap_while_streaming():
    client, _ = mk(lambda req: httpx.Response(200, content=b"x" * 100), max_bytes=50)
    with pytest.raises(DriveError) as ei:
        client.download(FID)
    assert ei.value.code == "too_large"


def test_download_content_length_over_cap_rejected_before_streaming():
    class Boom(httpx.SyncByteStream):
        def __iter__(self):
            raise AssertionError("body must not be read")
            yield b""

    client, _ = mk(
        lambda req: httpx.Response(200, headers={"Content-Length": "100"}, stream=Boom()),
        max_bytes=50,
    )
    with pytest.raises(DriveError) as ei:
        client.download(FID)
    assert ei.value.code == "too_large"


def test_download_status_mapping():
    for status, code in [(404, "download_failed"), (403, "not_shared")]:
        client, _ = mk(lambda req, s=status: jr({"error": {}}, s))
        with pytest.raises(DriveError) as ei:
            client.download(FID)
        assert ei.value.code == code


def test_api_key_never_appears_in_raised_error_messages():
    def collect(handler, fn):
        client, _ = mk(handler)
        with pytest.raises(DriveError) as ei:
            fn(client)
        e = ei.value
        texts = [str(e), repr(e), repr(e.args)]
        assert e.__cause__ is None
        assert e.__suppress_context__
        for t in texts:
            assert KEY not in t
        assert KEY not in repr(client)

    for status in (500, 403, 404, 429):
        collect(lambda req, s=status: jr({}, s), lambda c: c.download(FID))
        collect(lambda req, s=status: jr({}, s), lambda c: list(c.list_images(FID)))

    def boom(req):
        raise httpx.ConnectError(f"cannot reach {req.url}")

    collect(boom, lambda c: c.download(FID))


def test_client_context_manager_closes():
    with DriveClient(KEY, transport=httpx.MockTransport(lambda r: jr({}))) as c:
        assert c is not None
    c.close()  # idempotent


def test_settings_drive_api_key_from_env_and_not_in_repr(monkeypatch):
    monkeypatch.setenv("DRIVE_API_KEY", KEY)
    s = get_settings()
    assert s.drive_api_key == KEY
    assert KEY not in repr(s) and KEY not in str(s)
    assert isinstance(s, Settings)
    monkeypatch.delenv("DRIVE_API_KEY")
    assert get_settings().drive_api_key == ""

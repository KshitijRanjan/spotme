import io

import boto3
import pytest
from botocore.stub import Stubber
from PIL import Image

from spotme.config import Settings
from spotme.storage import InMemoryStorage, R2Storage, Storage, make_thumbnail

CACHE = "public, max-age=31536000, immutable"


def _settings() -> Settings:
    return Settings(
        database_url="",
        allowed_origins=[],
        rate_limit="10/minute",
        match_threshold=0.4,
        r2_endpoint_url="https://example.r2.cloudflarestorage.com",
        r2_access_key_id="AKIDEXAMPLE",
        r2_secret_access_key="secret-example",
        r2_bucket="bkt",
        public_base_url="https://cdn.example.com",
    )


@pytest.fixture
def r2():
    storage = R2Storage(_settings())
    with Stubber(storage.client) as stub:
        yield storage, stub


def test_put_sets_content_type_and_immutable_cache_control(r2):
    storage, stub = r2
    stub.add_response(
        "put_object",
        {},
        {
            "Bucket": "bkt",
            "Key": "events/e/orig/a.jpg",
            "Body": b"data",
            "ContentType": "image/jpeg",
            "CacheControl": CACHE,
        },
    )
    storage.put("events/e/orig/a.jpg", b"data", "image/jpeg")
    stub.assert_no_pending_responses()


def test_delete_prefix_paginates_and_batches(r2):
    storage, stub = r2
    prefix = "events/e/"
    keys = [f"events/e/orig/{i}.jpg" for i in range(1500)]
    page1, page2 = keys[:1000], keys[1000:]
    stub.add_response(
        "list_objects_v2",
        {
            "IsTruncated": True,
            "NextContinuationToken": "t1",
            "Contents": [{"Key": k} for k in page1],
        },
        {"Bucket": "bkt", "Prefix": prefix},
    )
    stub.add_response(
        "delete_objects",
        {"Deleted": [{"Key": k} for k in page1]},
        {
            "Bucket": "bkt",
            "Delete": {"Objects": [{"Key": k} for k in page1], "Quiet": True},
        },
    )
    stub.add_response(
        "list_objects_v2",
        {"IsTruncated": False, "Contents": [{"Key": k} for k in page2]},
        {"Bucket": "bkt", "Prefix": prefix, "ContinuationToken": "t1"},
    )
    stub.add_response(
        "delete_objects",
        {},
        {
            "Bucket": "bkt",
            "Delete": {"Objects": [{"Key": k} for k in page2], "Quiet": True},
        },
    )
    storage.delete_prefix(prefix)
    stub.assert_no_pending_responses()


def test_delete_prefix_empty_prefix_is_a_noop_error(r2):
    storage, _ = r2
    with pytest.raises(ValueError):
        storage.delete_prefix("")


def test_delete_prefix_raises_on_partial_failure_without_leaking_secrets(r2):
    storage, stub = r2
    stub.add_response(
        "list_objects_v2",
        {"IsTruncated": False, "Contents": [{"Key": "events/e/a"}]},
        {"Bucket": "bkt", "Prefix": "events/e/"},
    )
    stub.add_response(
        "delete_objects",
        {"Errors": [{"Key": "events/e/a", "Code": "AccessDenied", "Message": "no"}]},
        {"Bucket": "bkt", "Delete": {"Objects": [{"Key": "events/e/a"}], "Quiet": True}},
    )
    with pytest.raises(RuntimeError) as exc:
        storage.delete_prefix("events/e/")
    assert "secret-example" not in str(exc.value)


def test_client_configuration_does_not_expose_secret_in_repr():
    storage = R2Storage(_settings())
    assert "secret-example" not in repr(storage)
    assert storage.client.meta.endpoint_url == "https://example.r2.cloudflarestorage.com"
    assert storage.client.meta.region_name == "auto"
    assert isinstance(storage, Storage)
    assert boto3  # imported for the stubbed client


def test_in_memory_storage_put_and_delete_prefix():
    s = InMemoryStorage()
    s.put("events/a/orig/x.jpg", b"1", "image/jpeg")
    s.put("events/a/thumb/x.jpg.jpg", b"2", "image/jpeg")
    s.put("events/b/orig/y.jpg", b"3", "image/jpeg")
    assert isinstance(s, Storage)
    s.delete_prefix("events/a/")
    assert sorted(s.objects) == ["events/b/orig/y.jpg"]
    assert [k for k, *_ in s.put_calls].count("events/a/orig/x.jpg") == 1


def test_make_thumbnail_is_rgb_jpeg_within_max_side():
    img = Image.new("RGB", (1600, 800), (10, 200, 30))
    out = Image.open(io.BytesIO(make_thumbnail(img)))
    assert out.format == "JPEG"
    assert out.mode == "RGB"
    assert max(out.size) == 400
    assert out.size == (400, 200)


def test_make_thumbnail_does_not_upscale_and_handles_non_rgb():
    img = Image.new("RGBA", (100, 50), (0, 0, 0, 128))
    out = Image.open(io.BytesIO(make_thumbnail(img)))
    assert out.size == (100, 50)
    assert out.mode == "RGB"


def test_make_thumbnail_does_not_mutate_input():
    img = Image.new("RGB", (1000, 1000))
    make_thumbnail(img)
    assert img.size == (1000, 1000)

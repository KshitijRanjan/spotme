"""Object storage (Cloudflare R2 via the S3 API) and thumbnail helper."""

from __future__ import annotations

import io
import threading
from typing import Protocol, runtime_checkable

import boto3
from botocore.config import Config
from PIL import Image

from spotme.config import Settings

CACHE_CONTROL = "public, max-age=31536000, immutable"
DELETE_BATCH = 1000  # S3 DeleteObjects limit


@runtime_checkable
class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def delete_prefix(self, prefix: str) -> None: ...


def missing_r2_settings(settings: Settings) -> list[str]:
    """Names of the R2 env settings that are empty (all four are needed for R2Storage)."""
    required = {
        "R2_ENDPOINT_URL": settings.r2_endpoint_url,
        "R2_ACCESS_KEY_ID": settings.r2_access_key_id,
        "R2_SECRET_ACCESS_KEY": settings.r2_secret_access_key,
        "R2_BUCKET": settings.r2_bucket,
    }
    return [k for k, v in required.items() if not v]


class R2Storage:
    """Storage backed by an R2 bucket. Objects are immutable, so they get a year-long cache."""

    def __init__(self, settings: Settings, client=None) -> None:
        self._bucket = settings.r2_bucket
        # Not a dataclass and no secret attributes kept on self: repr never shows credentials.
        self.client = client or boto3.client(
            "s3",
            endpoint_url=settings.r2_endpoint_url,
            aws_access_key_id=settings.r2_access_key_id,
            aws_secret_access_key=settings.r2_secret_access_key,
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"max_attempts": 5, "mode": "standard"},
            ),
        )

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl=CACHE_CONTROL,
        )

    def delete_prefix(self, prefix: str) -> None:
        if not prefix:
            raise ValueError("refusing to delete an empty prefix")
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            keys = [obj["Key"] for obj in page.get("Contents", [])]
            for i in range(0, len(keys), DELETE_BATCH):
                batch = keys[i : i + DELETE_BATCH]
                resp = self.client.delete_objects(
                    Bucket=self._bucket,
                    Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True},
                )
                errors = resp.get("Errors") or []
                if errors:
                    first = errors[0]
                    raise RuntimeError(
                        f"failed to delete {len(errors)} object(s) under {prefix!r}; "
                        f"first: {first.get('Key')} ({first.get('Code')})"
                    )


class InMemoryStorage:
    """Test double: records every put and keeps the latest object per key."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.put_calls: list[tuple[str, str]] = []  # (key, content_type)
        self._lock = threading.Lock()

    def put(self, key: str, data: bytes, content_type: str) -> None:
        with self._lock:
            self.put_calls.append((key, content_type))
            self.objects[key] = (data, content_type)

    def delete_prefix(self, prefix: str) -> None:
        if not prefix:
            raise ValueError("refusing to delete an empty prefix")
        with self._lock:
            for key in [k for k in self.objects if k.startswith(prefix)]:
                del self.objects[key]


def make_thumbnail(image: Image.Image, max_side: int = 400) -> bytes:
    """JPEG (quality 80, RGB) thumbnail with longest side <= max_side; never upscales."""
    thumb = image.convert("RGB")  # convert returns a copy, so the caller's image is untouched
    thumb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    thumb.save(buf, "JPEG", quality=80, optimize=True)
    return buf.getvalue()

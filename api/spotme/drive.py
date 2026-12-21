"""Google Drive folder client (API-key access to public/link-shared folders).

The API key travels only as the ``key`` query parameter. Errors are built from status
codes and fixed codes, never from request/response URLs, so the key cannot leak into
exception messages, reprs or logs.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import httpx

API_BASE = "https://www.googleapis.com/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"
IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"})
_ID_RE = re.compile(r"[A-Za-z0-9_-]{10,}")
_FOLDER_PATH_RE = re.compile(r"/drive/(?:u/\d+/|mobile/)?folders/([^/]+)/?")
_RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded"}
_RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5
MAX_RETRY_AFTER = 60


class DriveError(Exception):
    """Drive failure. ``code``: not_found|not_shared|quota|download_failed|too_large."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    mime: str
    size: int | None


def _valid_id(value: str) -> bool:
    return bool(_ID_RE.fullmatch(value))


def parse_folder_id(url: str) -> str:
    """Extract a Drive folder id from a share link (or accept a bare id)."""
    bad = ValueError("not a drive folder link")
    text = (url or "").strip()
    if not text:
        raise bad
    if _valid_id(text):
        return text
    try:
        parts = urlparse(text)
    except ValueError:
        raise bad from None
    if parts.scheme not in ("http", "https") or parts.hostname != "drive.google.com":
        raise bad
    candidate = None
    m = _FOLDER_PATH_RE.fullmatch(parts.path)
    if m:
        candidate = m.group(1)
    elif parts.path.rstrip("/") in ("/open", "/folderview"):
        ids = parse_qs(parts.query).get("id")
        candidate = ids[0] if ids else None
    if candidate is None or not _valid_id(candidate):
        raise bad
    return candidate


def _check_id(value: str) -> None:
    if not isinstance(value, str) or not _valid_id(value):
        raise ValueError("invalid drive id")


def _error_reason(resp: httpx.Response) -> str:
    try:
        return resp.json()["error"]["errors"][0]["reason"] or ""
    except (ValueError, KeyError, IndexError, TypeError):
        return ""


def _retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("Retry-After", "").strip()
    if raw.isdigit():
        return min(int(raw), MAX_RETRY_AFTER)
    return None


class DriveClient:
    def __init__(
        self,
        api_key: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_bytes: int = 40_000_000,
    ) -> None:
        self._key = api_key
        self._sleep = sleep
        self._max_bytes = max_bytes
        self._http = httpx.Client(transport=transport, timeout=httpx.Timeout(30.0, connect=10.0))
        self.skipped_folders: list[str] = []

    def __enter__(self) -> DriveClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # -- transport -------------------------------------------------------------------

    def _get(self, path: str, params: dict[str, str]) -> httpx.Response:
        """GET with retry. Returns an open streaming 200 response (caller must close).

        Raises DriveError built from status/reason only (never from URLs).
        """
        query = {**params, "key": self._key}
        final = "download_failed"
        for attempt in range(MAX_ATTEMPTS):
            delay: float | None = None
            try:
                resp = self._http.send(
                    self._http.build_request("GET", f"{API_BASE}{path}", params=query),
                    stream=True,
                )
            except httpx.TransportError:
                final = "download_failed"
                resp = None
            if resp is not None:
                if resp.status_code == 200:
                    return resp
                try:
                    resp.read()
                    status, reason, delay = (
                        resp.status_code,
                        _error_reason(resp),
                        _retry_after(resp),
                    )
                except httpx.TransportError:
                    status, reason = 599, ""
                finally:
                    resp.close()
                if status == 403 and reason == "dailyLimitExceeded":
                    raise DriveError("quota") from None
                if status == 429 or (status == 403 and reason in _RATE_REASONS):
                    final = "quota"
                elif status in _RETRY_STATUSES or status == 599:
                    final = "download_failed"
                elif status == 404:
                    raise DriveError("not_found") from None
                elif status in (401, 403):
                    raise DriveError("not_shared") from None
                else:
                    raise DriveError("download_failed") from None
            if attempt == MAX_ATTEMPTS - 1:
                break
            self._sleep(delay if delay is not None else 2**attempt)
        raise DriveError(final) from None

    def _get_json(self, path: str, params: dict[str, str]) -> dict:
        resp = self._get(path, params)
        try:
            return resp.json() if resp.read() else {}
        except (ValueError, httpx.TransportError):
            raise DriveError("download_failed") from None
        finally:
            resp.close()

    # -- public API ------------------------------------------------------------------

    def list_images(self, folder_id: str) -> Iterator[DriveFile]:
        _check_id(folder_id)
        self.skipped_folders = []
        meta = self._get_json(
            f"/files/{folder_id}", {"fields": "id,mimeType", "supportsAllDrives": "true"}
        )
        if meta.get("mimeType") != FOLDER_MIME:
            raise DriveError("not_found")
        stack = [folder_id]
        visited = {folder_id}
        while stack:
            current = stack.pop()
            try:
                files = list(self._list_folder(current))
            except DriveError as e:
                if e.code in ("not_found", "not_shared") and current != folder_id:
                    self.skipped_folders.append(current)
                    continue
                raise
            for f in files:
                mime = f.get("mimeType")
                if mime == FOLDER_MIME:
                    fid = f.get("id", "")
                    if _valid_id(fid) and fid not in visited:
                        visited.add(fid)
                        stack.append(fid)
                elif mime in IMAGE_MIMES:
                    size = f.get("size")
                    yield DriveFile(
                        id=f["id"],
                        name=f.get("name", ""),
                        mime=mime,
                        size=int(size) if isinstance(size, str) and size.isdigit() else None,
                    )

    def _list_folder(self, folder_id: str) -> Iterator[dict]:
        token: str | None = None
        while True:
            params = {
                "q": f"'{folder_id}' in parents and trashed=false",
                "fields": "nextPageToken,files(id,name,mimeType,size,shortcutDetails)",
                "pageSize": "1000",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if token:
                params["pageToken"] = token
            body = self._get_json("/files", params)
            yield from body.get("files", [])
            token = body.get("nextPageToken")
            if not token:
                return

    def download(self, file_id: str) -> bytes:
        _check_id(file_id)
        try:
            resp = self._get(f"/files/{file_id}", {"alt": "media", "supportsAllDrives": "true"})
        except DriveError as e:
            raise DriveError("download_failed" if e.code == "not_found" else e.code) from None
        try:
            declared = resp.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > self._max_bytes:
                raise DriveError("too_large")
            buf = bytearray()
            try:
                for chunk in resp.iter_bytes():
                    buf += chunk
                    if len(buf) > self._max_bytes:
                        raise DriveError("too_large")
            except httpx.TransportError:
                raise DriveError("download_failed") from None
            return bytes(buf)
        finally:
            resp.close()

"""HTTP routes. Selfie bytes live only in memory: never written to disk, never logged."""

import asyncio
import logging
import re
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.middleware.cors import CORSMiddleware

from spotme import repo, search
from spotme.config import Settings
from spotme.engine import FaceEngine
from spotme.expiry import _is_expired
from spotme.images import MAX_BYTES, SELFIE_MAX_PIXELS, ImageError, load_image

log = logging.getLogger("spotme")

SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Multipart framing (boundaries, headers) on top of the file itself.
BODY_OVERHEAD = 64 * 1024
MAX_BODY = MAX_BYTES + BODY_OVERHEAD
RETRY_AFTER = {"Retry-After": "5"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, headers: dict[str, str] | None = None):
        self.status = status
        self.code = code
        self.headers = headers


def _err(status: int, code: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status, headers=headers)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z") if dt else None


def _check_live(event) -> None:
    """410 for an ended or expired event (same rule as admin sync and the purge job)."""
    if _is_expired(event, datetime.now(UTC)):
        raise ApiError(410, "expired")


def _client_key_func(trust_proxy: bool, hops: int):
    """Rate-limit key. Behind a trusted proxy the client is the X-Forwarded-For entry `hops`
    positions from the RIGHT (the proxy appends the real peer; anything left of that is
    client-supplied and spoofable). Missing/short header falls back to the socket address."""

    def key(request: Request) -> str:
        if trust_proxy:
            parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",")]
            parts = [p for p in parts if p]
            if len(parts) >= hops:
                return parts[-hops]
        return request.client.host if request.client else "unknown"

    return key


async def _capped_stream(request: Request) -> AsyncGenerator[bytes, None]:
    """Request body chunks, aborting once MAX_BODY bytes are exceeded (no Content-Length trust)."""
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY:
            raise ApiError(400, "too_large")
        yield chunk


async def _read_upload(request: Request) -> tuple[bytes, str]:
    """Parse the multipart body in memory and return (file bytes, declared content type)."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > MAX_BODY:
                raise ApiError(400, "too_large")
        except ValueError:
            raise ApiError(400, "corrupt") from None
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise ApiError(400, "bad_type")
    parser = MultiPartParser(
        request.headers,
        _capped_stream(request),
        max_files=1,
        max_fields=1,
        max_part_size=1024 * 1024,  # non-file fields / headers only
    )
    # Starlette's default spools files above 1 MB to a temp file on disk. Keep the whole
    # (<= MAX_BODY) upload in RAM so a selfie never touches disk.
    parser.spool_max_size = MAX_BODY + 1
    try:
        form = await parser.parse()
    except MultiPartException:
        raise ApiError(400, "corrupt") from None
    upload = form.get("file")
    if not isinstance(upload, UploadFile):
        raise ApiError(400, "corrupt")
    try:
        data = await upload.read()
        return data, upload.content_type or ""
    finally:
        await upload.close()


def create_app(
    settings: Settings,
    engine: FaceEngine,
    pool: Any,
    *,
    storage: Any = None,
    runner: Any = None,
) -> FastAPI:
    """Guest routes plus the /admin router (disabled unless `settings.admin_secret` is set).

    `storage` (delete) and `runner` (sync) are optional: without them those admin routes
    answer 503; nothing ever falls back to a fake.
    """
    from spotme import admin  # admin imports ApiError/SLUG_RE from this module

    app = FastAPI(title="SpotMe API", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.pool = pool
    app.state.engine = engine
    limiter = Limiter(
        key_func=_client_key_func(settings.trust_proxy, settings.trust_proxy_hops),
        storage_uri="memory://",
    )
    app.state.limiter = limiter
    router = APIRouter()
    base = settings.public_base_url.rstrip("/")

    def _db_event(slug: str):
        with pool.connection() as conn:
            return repo.get_event(conn, slug)

    def _db_ping() -> None:
        with pool.connection(timeout=3) as conn:
            conn.execute("SELECT 1")

    def _match(data: bytes, content_type: str, event_id) -> list:
        img = load_image(data, content_type, max_bytes=MAX_BYTES, max_pixels=SELFIE_MAX_PIXELS)
        faces = engine.embed_faces(img)
        if not faces:
            raise ApiError(422, "no_face")
        with pool.connection() as conn:
            return search.find_photos(
                conn, event_id, faces[0].vector, settings.match_threshold, limit=2000
            )

    @router.get("/health")
    async def health():
        if not engine.ready:
            return _err(503, "unavailable", RETRY_AFTER)
        try:
            await asyncio.to_thread(_db_ping)
        except Exception:
            return _err(503, "unavailable", RETRY_AFTER)
        return {"status": "ok"}

    @router.get("/events/{slug}")
    async def get_event(slug: str):
        if not SLUG_RE.match(slug):
            raise ApiError(404, "not_found")
        event = await asyncio.to_thread(_db_event, slug)
        if event is None:
            raise ApiError(404, "not_found")
        _check_live(event)
        return {"slug": event.slug, "name": event.name, "expires_at": _iso(event.expires_at)}

    @router.post("/events/{slug}/find-me")
    @limiter.limit(settings.rate_limit)
    async def find_me(slug: str, request: Request):
        if not SLUG_RE.match(slug):
            raise ApiError(404, "not_found")
        if not engine.ready:  # before touching the body
            raise ApiError(503, "unavailable", RETRY_AFTER)
        event = await asyncio.to_thread(_db_event, slug)
        if event is None:
            raise ApiError(404, "not_found")
        _check_live(event)  # before reading the body: no selfie work for an ended event
        data, content_type = await _read_upload(request)
        try:
            photos = await asyncio.to_thread(_match, data, content_type, event.id)
        except ImageError as e:
            raise ApiError(400, e.code) from None
        return {
            "photos": [
                {"id": str(p.id), "url": f"{base}/{p.key}", "thumb_url": f"{base}/{p.thumb_key}"}
                for p in photos
            ]
        }

    app.include_router(router)
    app.include_router(admin.create_admin_router(settings, pool, storage, runner))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        if admin.is_admin_path(request.scope.get("path", "")):
            return _err(422, "invalid_request")  # no echo of the submitted values
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return _err(exc.status, exc.code, exc.headers)

    @app.exception_handler(RateLimitExceeded)
    async def _rate_limited(request: Request, exc: RateLimitExceeded):
        return _err(429, "rate_limited")

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        return _err(exc.status_code, "not_found" if exc.status_code == 404 else "bad_request")

    # Catch-all as a middleware registered BEFORE CORS, so it sits inside CORSMiddleware: the 500
    # carries CORS headers and nothing is re-raised to the server (which would log the message).
    @app.middleware("http")
    async def _internal_errors(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:
            # Class name only: no message/traceback, which could echo request data.
            log.error("unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
            return _err(500, "internal")

    # Between CORS and the catch-all: /admin is guarded before routing and body parsing.
    # Admin is server-to-server only: X-Admin-Secret is NOT in the guest CORS allow-list.
    app.middleware("http")(admin.admin_guard(settings))

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
        expose_headers=["Retry-After"],
    )
    return app

"""Owner-only admin API under /admin, called server-to-server by the admin Worker.

Access: `X-Admin-Secret` must equal `Settings.admin_secret` (constant-time compare). With no
secret configured, or one shorter than MIN_SECRET_LEN characters, every /admin path answers
404 as if absent (`admin_enabled` is the one predicate both guards use). The check runs twice: in a
middleware (before routing and body parsing, so nothing about the routes leaks) and as a
router dependency (so the router is never reachable unguarded).

Never logged or returned: the secret, the Drive link or folder id, exception messages.
"""

from __future__ import annotations

import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import psycopg.errors
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from spotme import drive, repo
from spotme.config import Settings
from spotme.jobs import JobRunner
from spotme.routes import SLUG_RE, ApiError
from spotme.storage import Storage

log = logging.getLogger("spotme")

PREFIX = "/admin"
HEADER = "X-Admin-Secret"
SLUG_ATTEMPTS = 5
SLUG_CONSTRAINT = "events_slug_key"  # UNIQUE (slug) in migrations/001_init.sql
MIN_SECRET_LEN = 32  # characters; `openssl rand -hex 32` gives 64
SHORT_SECRET_WARNING = "ADMIN_SECRET is shorter than 32 characters; admin API disabled"
JOB_START_FAILED = "Could not start the import."
EVENT_DELETED = "Event deleted."


def is_admin_path(path: str) -> bool:
    return path == PREFIX or path.startswith(PREFIX + "/")


def _secret_matches(expected: str, provided: str | None) -> bool:
    # Starlette decodes header bytes as latin-1, so encoding back gives the raw wire bytes;
    # the configured secret is compared as UTF-8. Both sides are bytes: no str/ASCII pitfalls.
    try:
        got = (provided or "").encode("latin-1")
    except UnicodeEncodeError:
        got = b""
    return hmac.compare_digest(got, expected.encode("utf-8")) and bool(provided)


def admin_enabled(settings: Settings) -> bool:
    """The admin API exists only with a configured secret of at least MIN_SECRET_LEN chars."""
    return len(settings.admin_secret) >= MIN_SECRET_LEN


def check_admin(settings: Settings, request: Request) -> None:
    """404 when the admin API is disabled, 401 unless the shared secret matches."""
    if not admin_enabled(settings):
        raise ApiError(404, "not_found")
    if not _secret_matches(settings.admin_secret, request.headers.get(HEADER)):
        raise ApiError(401, "unauthorized")


def admin_guard(settings: Settings):
    """HTTP middleware: guard every /admin path and mark admin responses no-store."""

    async def guard(request: Request, call_next):
        if not is_admin_path(request.scope.get("path", "")):
            return await call_next(request)
        try:
            check_admin(settings, request)
        except ApiError as e:
            resp = JSONResponse({"error": e.code}, status_code=e.status)
        else:
            resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return guard


# -- bodies ------------------------------------------------------------------------------


class CreateEventBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    drive_url: Annotated[str, StringConstraints(max_length=2048)]
    expires_in_days: int = Field(default=30, ge=1, le=365)


class ExtendBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    days: int = Field(ge=1, le=365)


# -- helpers -----------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z") if dt else None


def _is_ended(event: repo.Event, now: datetime) -> bool:
    return event.ended_at is not None or (event.expires_at is not None and event.expires_at <= now)


def _check_slug(slug: str) -> None:
    if not SLUG_RE.match(slug):
        raise ApiError(404, "not_found")


def _event_json(row: repo.AdminEvent) -> dict[str, Any]:
    # Deliberately no drive_folder_id / Drive URL: the folder link is owner-private.
    e, j = row.event, row.job
    return {
        "slug": e.slug,
        "name": e.name,
        "photo_count": row.photo_count,
        "created_at": _iso(e.created_at),
        "expires_at": _iso(e.expires_at),
        "ended_at": _iso(e.ended_at),
        "import": None
        if j is None
        else {
            "state": j.state,
            "total": j.total,
            "done": j.done,
            "failed": j.failed,
            "skipped": j.skipped,
            "error": j.error,
        },
    }


def create_admin_router(
    settings: Settings,
    pool: Any,
    storage: Storage | None,
    runner: JobRunner | None,
) -> APIRouter:
    if settings.admin_secret and not admin_enabled(settings):
        log.warning(SHORT_SECRET_WARNING)  # never the value, nor any part of it

    def require_admin(request: Request) -> None:
        check_admin(settings, request)

    router = APIRouter(prefix=PREFIX, dependencies=[Depends(require_admin)])

    @router.post("/events", status_code=201)
    def create_event(body: CreateEventBody):
        try:
            folder_id = drive.parse_folder_id(body.drive_url)
        except ValueError:
            raise ApiError(422, "bad_drive_link") from None
        expires_at = _now() + timedelta(days=body.expires_in_days)
        for _ in range(SLUG_ATTEMPTS):
            slug = secrets.token_urlsafe(12)
            # A leading "-" would read as a CLI option in `spotme import-drive <slug>`.
            if not SLUG_RE.match(slug) or slug.startswith("-"):
                continue
            try:
                with pool.connection() as conn:
                    repo.create_event_admin(conn, slug, body.name, folder_id, expires_at)
            except psycopg.errors.UniqueViolation as e:
                if e.diag.constraint_name != SLUG_CONSTRAINT:
                    raise  # some other uniqueness problem: never mask it by retrying
                continue
            return JSONResponse(
                {"slug": slug, "name": body.name, "expires_at": _iso(expires_at)},
                status_code=201,
            )
        log.error("admin create: no unique slug after %d attempts", SLUG_ATTEMPTS)
        raise ApiError(500, "internal")

    @router.get("/events")
    def list_events():
        with pool.connection() as conn:
            rows = repo.list_admin_events(conn)
        return [_event_json(r) for r in rows]

    @router.get("/events/{slug}")
    def get_event(slug: str):
        _check_slug(slug)
        with pool.connection() as conn:
            rows = repo.list_admin_events(conn, slug=slug)
        if not rows:
            raise ApiError(404, "not_found")
        return _event_json(rows[0])

    @router.post("/events/{slug}/sync", status_code=202)
    def sync(slug: str):
        _check_slug(slug)
        if runner is None:
            raise ApiError(503, "job_runner_not_configured")
        with pool.connection() as conn:
            event = repo.get_event(conn, slug)
            if event is None:
                raise ApiError(404, "not_found")
            if _is_ended(event, _now()):
                raise ApiError(410, "expired")
            if not event.drive_folder_id:
                raise ApiError(409, "no_drive_folder")
            try:
                job_id = repo.start_import_job(conn, event.id)
            except repo.ImportAlreadyRunning:
                raise ApiError(409, "import_running") from None
        try:
            runner.run_import(slug, str(job_id))
        except Exception as e:
            log.error("admin sync: job start failed (%s)", type(e).__name__)
            with pool.connection() as conn:
                repo.update_import_job(
                    conn, job_id, state="failed", error=JOB_START_FAILED, finished_at=_now()
                )
            raise ApiError(502, "job_start_failed") from None
        return JSONResponse({"job_id": str(job_id)}, status_code=202)

    @router.post("/events/{slug}/extend")
    def extend(slug: str, body: ExtendBody):
        _check_slug(slug)
        try:
            with pool.connection() as conn:
                expires_at = repo.extend_event(conn, slug, body.days, _now())
        except LookupError:
            raise ApiError(404, "not_found") from None
        except repo.EventEnded:
            raise ApiError(410, "expired") from None
        return {"expires_at": _iso(expires_at)}

    @router.delete("/events/{slug}", status_code=204)
    def delete(slug: str):
        _check_slug(slug)
        if storage is None:
            raise ApiError(503, "storage_not_configured")
        with pool.connection() as conn:
            event = repo.get_event(conn, slug)
            if event is None:
                raise ApiError(404, "not_found")
            repo.fail_active_import_jobs(conn, event.id, EVENT_DELETED)
        prefix = f"events/{event.slug}/"
        # Objects first: if this fails the rows stay, so the delete can simply be retried.
        try:
            storage.delete_prefix(prefix)
        except Exception as e:
            log.error("admin delete: storage delete failed (%s)", type(e).__name__)
            raise ApiError(502, "storage_delete_failed") from None
        with pool.connection() as conn:
            repo.delete_event(conn, event.slug)
        # Sweep again: an import still running may have uploaded a file in between.
        try:
            storage.delete_prefix(prefix)
        except Exception as e:
            log.warning("admin delete: storage sweep failed (%s)", type(e).__name__)
        return Response(status_code=204)

    return router

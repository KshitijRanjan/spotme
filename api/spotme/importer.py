"""Import a Google Drive folder into an event: download, downsize, embed, store, record.

Idempotent by Drive file id (`photos.source_id`). One bad file never aborts the batch; the
job row (`import_jobs`) carries progress and a short, secret-free final error.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from spotme import repo
from spotme.drive import DriveError
from spotme.expiry import _is_expired
from spotme.images import ORIGINAL_MAX_SIDE, ImageError, encode_original, load_image
from spotme.storage import make_thumbnail

PROGRESS_EVERY = 10
MAX_FILE_BYTES = 40_000_000  # larger Drive files are skipped (spec), not failed

_DRIVE_ERRORS = {
    "not_found": "Folder not found. Check the link.",
    "not_shared": "Folder is not shared. Set it to 'anyone with the link' and sync again.",
    "quota": "Google Drive rate limit. Try again later.",
}
_DRIVE_ERROR_DEFAULT = "Could not read the Drive folder."


@dataclass(frozen=True)
class ImportSummary:
    """`imported` counts every photo stored, including the `no_face` ones (as `spotme index`).

    Counter semantics (same for the import_jobs row): `done` = imported only (incl. no_face);
    `skipped` and `failed` are separate. Progress for a UI is (done + skipped + failed) / total.
    """

    total: int
    imported: int
    skipped: int
    no_face: int
    failed: int
    error: str | None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def drive_error_message(code: str) -> str:
    return _DRIVE_ERRORS.get(code, _DRIVE_ERROR_DEFAULT)


def _event_active(pool, slug: str, now) -> bool:
    """Event exists, is not ended and not past its expiry (one indexed query)."""
    with pool.connection() as conn:
        ev = repo.get_event(conn, slug)
    return ev is not None and not _is_expired(ev, now())


def _failure_reason(e: Exception) -> str:
    """Secret-free reason: fixed codes only, never the exception message."""
    return e.code if isinstance(e, (DriveError, ImageError)) else type(e).__name__


def _import_one(file, slug, event_id, pool, engine, storage, drive) -> str:
    """Return 'imported' | 'skipped' | 'no_face'. Raises on any per-file failure."""
    with pool.connection() as conn:
        if repo.photo_exists_by_source(conn, event_id, file.id):
            return "skipped"
    if file.size is not None and file.size > MAX_FILE_BYTES:
        return "skipped"
    data = drive.download(file.id)
    image = load_image(data, file.mime, max_bytes=None, max_side=ORIGINAL_MAX_SIDE)
    del data
    faces = engine.embed_faces(image)
    thumb = make_thumbnail(image)
    original, content_type = encode_original(image)
    del image
    key = f"events/{slug}/orig/{file.id}.jpg"
    thumb_key = f"events/{slug}/thumb/{file.id}.jpg"
    # Upload first, DB row last: a crash never leaves a row pointing at a missing object.
    storage.put(key, original, content_type)
    storage.put(thumb_key, thumb, "image/jpeg")
    try:
        with pool.connection() as conn:
            added = repo.add_photo(
                conn, event_id, key, thumb_key, [f.vector for f in faces], source_id=file.id
            )
    except repo.EventEnded:
        # Purged while this file was in flight: its rows are refused, and every object of
        # the ended event goes (the purge sweep may already have run).
        storage.delete_prefix(f"events/{slug}/")
        raise
    if added is None:  # another run imported it meanwhile
        return "skipped"
    return "imported" if faces else "no_face"


def run_import(
    slug: str,
    *,
    pool,
    engine,
    storage,
    drive,
    job_id: UUID | None = None,
    now=_utcnow,
) -> ImportSummary:
    """Run one import. Raises LookupError (no such event) and repo.ImportAlreadyRunning
    (job_id None and another job is active) before touching anything; a crash re-raises
    after marking the job failed."""
    with pool.connection() as conn:
        event = repo.get_event(conn, slug)
        if event is None:
            raise LookupError(slug)
        if job_id is None:
            job_id = repo.start_import_job(conn, event.id)

    counts = {"imported": 0, "skipped": 0, "no_face": 0, "failed": 0}
    total = 0
    error: str | None = None

    def progress(**extra) -> None:
        # `done` = imported (incl. no_face) only; skipped/failed are separate counters.
        with pool.connection() as conn:
            repo.update_import_job(
                conn,
                job_id,
                done=counts["imported"] + counts["no_face"],
                failed=counts["failed"],
                skipped=counts["skipped"],
                **extra,
            )

    def finish() -> ImportSummary:
        progress(
            state="failed" if error else "done",
            error=error,
            finished_at=now(),
        )
        return ImportSummary(
            total=total,
            imported=counts["imported"] + counts["no_face"],
            skipped=counts["skipped"],
            no_face=counts["no_face"],
            failed=counts["failed"],
            error=error,
        )

    try:
        with pool.connection() as conn:
            repo.update_import_job(conn, job_id, state="running", started_at=now())
        if _is_expired(event, now()):
            error = "Event has ended."
            return finish()
        if not event.drive_folder_id:
            error = "No Drive folder set."
            return finish()
        try:
            files = list(drive.list_images(event.drive_folder_id))
        except DriveError as e:
            error = drive_error_message(e.code)
            return finish()
        total = len(files)
        progress(total=total)

        for n, file in enumerate(files, start=1):
            if not _event_active(pool, slug, now):  # before any download/upload
                error = "Event removed or ended."
                break
            try:
                counts[_import_one(file, slug, event.id, pool, engine, storage, drive)] += 1
            except Exception as e:  # one bad file must never abort the run
                counts["failed"] += 1
                print(f"spotme: drive file {file.id} failed: {_failure_reason(e)}", file=sys.stderr)
            if n % PROGRESS_EVERY == 0:
                progress()
        return finish()
    except BaseException:
        try:
            progress(state="failed", error="Import crashed.", finished_at=now())
        except Exception:
            pass
        raise

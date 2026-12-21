"""Events, photos and face vectors."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import numpy as np
import psycopg

from spotme.vectors import to_literal


@dataclass(frozen=True)
class Event:
    id: UUID
    slug: str
    name: str
    created_at: datetime
    drive_folder_id: str | None = None
    expires_at: datetime | None = None
    ended_at: datetime | None = None


@dataclass(frozen=True)
class ImportJob:
    id: UUID
    event_id: UUID
    state: str
    total: int
    done: int
    failed: int
    skipped: int
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ImportAlreadyRunning(Exception):
    """An import for this event is already queued or running."""


class EventEnded(Exception):
    """The event was purged; it can never be extended or revived."""


_EVENT_COLS = "id, slug, name, created_at, drive_folder_id, expires_at, ended_at"
_JOB_COLS = (
    "id, event_id, state, total, done, failed, skipped, error, created_at, started_at, finished_at"
)
JOB_STATES = ("queued", "running", "done", "failed")
_JOB_UPDATABLE = (
    "state",
    "total",
    "done",
    "failed",
    "skipped",
    "error",
    "started_at",
    "finished_at",
)
STALE_JOB_INTERVAL = "6 hours"  # a running job older than this is dead (Cloud Run task timeout)
QUEUED_STALE_INTERVAL = "15 minutes"  # a job nobody picked up (execution never started)
JOB_TIMED_OUT = "Import timed out."


def _event(row) -> Event:
    return Event(
        id=row[0],
        slug=row[1],
        name=row[2],
        created_at=row[3],
        drive_folder_id=row[4],
        expires_at=row[5],
        ended_at=row[6],
    )


def create_event(conn: psycopg.Connection, slug: str, name: str) -> UUID:
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO events (slug, name) VALUES (%s, %s) RETURNING id", (slug, name)
        ).fetchone()
    return row[0]


def get_event(conn: psycopg.Connection, slug: str) -> Event | None:
    row = conn.execute(f"SELECT {_EVENT_COLS} FROM events WHERE slug = %s", (slug,)).fetchone()
    return _event(row) if row else None


def list_events(conn: psycopg.Connection) -> list[Event]:
    rows = conn.execute(f"SELECT {_EVENT_COLS} FROM events ORDER BY created_at, slug").fetchall()
    return [_event(r) for r in rows]


def delete_event(conn: psycopg.Connection, slug: str) -> None:
    with conn.transaction():
        conn.execute("DELETE FROM events WHERE slug = %s", (slug,))


def add_photo(
    conn: psycopg.Connection,
    event_id: UUID,
    key: str,
    thumb_key: str,
    vectors: list[np.ndarray],
    source_id: str | None = None,
) -> UUID | None:
    """Insert a photo and its faces atomically.

    None if (event_id, key) or (event_id, source_id) already exists. Raises EventEnded if the
    event was purged or no longer exists: the share lock serialises with `purge_event_rows`
    (FOR UPDATE), so a photo can never be added to an event after its rows were purged.
    """
    literals = [to_literal(v) for v in vectors]  # validate before touching the DB
    with conn.transaction():
        ev = conn.execute(
            "SELECT ended_at FROM events WHERE id = %s FOR SHARE", (event_id,)
        ).fetchone()
        if ev is None or ev[0] is not None:  # purged, or deleted while this photo was in flight
            raise EventEnded(str(event_id))
        row = conn.execute(
            "INSERT INTO photos (event_id, key, thumb_key, source_id) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING RETURNING id",
            (event_id, key, thumb_key, source_id),
        ).fetchone()
        if row is None:
            return None
        photo_id = row[0]
        if literals:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO faces (photo_id, event_id, embedding) VALUES (%s, %s, %s::vector)",
                    [(photo_id, event_id, lit) for lit in literals],
                )
    return photo_id


def photo_exists(conn: psycopg.Connection, event_id: UUID, key: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM photos WHERE event_id = %s AND key = %s", (event_id, key)
    ).fetchone()
    return row is not None


def photo_count(conn: psycopg.Connection, event_id: UUID) -> int:
    return conn.execute("SELECT count(*) FROM photos WHERE event_id = %s", (event_id,)).fetchone()[
        0
    ]


def photo_exists_by_source(conn: psycopg.Connection, event_id: UUID, source_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM photos WHERE event_id = %s AND source_id = %s", (event_id, source_id)
    ).fetchone()
    return row is not None


def set_event_admin_fields(
    conn: psycopg.Connection,
    event_id: UUID,
    drive_folder_id: str | None,
    expires_at: datetime | None,
) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE events SET drive_folder_id = %s, expires_at = %s WHERE id = %s",
            (drive_folder_id, expires_at, event_id),
        )


def extend_event(conn: psycopg.Connection, slug: str, days: int, now: datetime) -> datetime:
    """New expires_at = max(expires_at or now, now) + days. Never revives an ended event."""
    if not 1 <= days <= 365:
        raise ValueError("days must be between 1 and 365")
    with conn.transaction():
        row = conn.execute(
            "SELECT id, expires_at, ended_at FROM events WHERE slug = %s FOR UPDATE", (slug,)
        ).fetchone()
        if row is None:
            raise LookupError(slug)
        event_id, expires_at, ended_at = row
        if ended_at is not None:
            raise EventEnded(slug)
        new = max(expires_at or now, now) + timedelta(days=days)
        conn.execute("UPDATE events SET expires_at = %s WHERE id = %s", (new, event_id))
    return new


def expired_events(conn: psycopg.Connection, now: datetime) -> list[Event]:
    rows = conn.execute(
        f"SELECT {_EVENT_COLS} FROM events "
        "WHERE expires_at IS NOT NULL AND expires_at <= %s AND ended_at IS NULL "
        "ORDER BY expires_at, slug",
        (now,),
    ).fetchall()
    return [_event(r) for r in rows]


def recently_ended_events(conn: psycopg.Connection, since: datetime) -> list[Event]:
    """Events whose ended_at is set and >= since (oldest end first)."""
    rows = conn.execute(
        f"SELECT {_EVENT_COLS} FROM events "
        "WHERE ended_at IS NOT NULL AND ended_at >= %s ORDER BY ended_at, slug",
        (since,),
    ).fetchall()
    return [_event(r) for r in rows]


def mark_ended(conn: psycopg.Connection, event_id: UUID, now: datetime) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE events SET ended_at = %s WHERE id = %s AND ended_at IS NULL",
            (now, event_id),
        )


def purge_event_rows(conn: psycopg.Connection, event_id: UUID, now: datetime) -> int:
    """Atomically delete the event's photos (faces cascade) and mark it ended; the events
    row itself is kept. Returns the number of photos deleted."""
    with conn.transaction():
        conn.execute("SELECT 1 FROM events WHERE id = %s FOR UPDATE", (event_id,))
        cur = conn.execute("DELETE FROM photos WHERE event_id = %s", (event_id,))
        deleted = cur.rowcount
        mark_ended(conn, event_id, now)
    return deleted


def _job(row) -> ImportJob:
    return ImportJob(*row)


def reap_stale_import_jobs(conn: psycopg.Connection, event_id: UUID | None = None) -> int:
    """Fail queued jobs older than 15 minutes and running jobs past STALE_JOB_INTERVAL.

    One idempotent UPDATE (safe to race with itself); `event_id` None reaps every event.
    """
    scope = "event_id = %s AND " if event_id is not None else ""
    with conn.transaction():
        cur = conn.execute(
            "UPDATE import_jobs SET state = 'failed', error = %s, finished_at = now() "
            f"WHERE {scope}("
            f"(state = 'running' AND COALESCE(started_at, created_at) "
            f"< now() - interval '{STALE_JOB_INTERVAL}') OR "
            f"(state = 'queued' AND created_at < now() - interval '{QUEUED_STALE_INTERVAL}'))",
            (JOB_TIMED_OUT, *((event_id,) if event_id is not None else ())),
        )
    return cur.rowcount


def start_import_job(conn: psycopg.Connection, event_id: UUID) -> UUID:
    """Create a queued job; race-safe per event. Raises ImportAlreadyRunning."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(event_id),))
        reap_stale_import_jobs(conn, event_id)
        active = conn.execute(
            "SELECT 1 FROM import_jobs WHERE event_id = %s AND state IN ('queued', 'running')",
            (event_id,),
        ).fetchone()
        if active:
            raise ImportAlreadyRunning(str(event_id))
        row = conn.execute(
            "INSERT INTO import_jobs (event_id, state) VALUES (%s, 'queued') RETURNING id",
            (event_id,),
        ).fetchone()
    return row[0]


def update_import_job(conn: psycopg.Connection, job_id: UUID, **fields) -> None:
    unknown = set(fields) - set(_JOB_UPDATABLE)
    if unknown:
        raise ValueError(f"unknown import job fields: {sorted(unknown)}")
    if "state" in fields and fields["state"] not in JOB_STATES:
        raise ValueError(f"invalid state: {fields['state']!r}")
    cols = [c for c in _JOB_UPDATABLE if c in fields]  # whitelisted names only
    if not cols:
        return
    sets = ", ".join(f"{c} = %s" for c in cols)
    with conn.transaction():
        conn.execute(
            f"UPDATE import_jobs SET {sets} WHERE id = %s",
            [fields[c] for c in cols] + [job_id],
        )


def latest_import_job(conn: psycopg.Connection, event_id: UUID) -> ImportJob | None:
    row = conn.execute(
        f"SELECT {_JOB_COLS} FROM import_jobs WHERE event_id = %s "
        "ORDER BY created_at DESC, id LIMIT 1",
        (event_id,),
    ).fetchone()
    return _job(row) if row else None


# -- admin API (Task 20) -------------------------------------------------------------------


@dataclass(frozen=True)
class AdminEvent:
    event: Event
    photo_count: int
    job: ImportJob | None  # latest import job, if any


def create_event_admin(
    conn: psycopg.Connection,
    slug: str,
    name: str,
    drive_folder_id: str,
    expires_at: datetime,
) -> UUID:
    """Create an event with its Drive folder and expiry atomically (nothing on failure)."""
    with conn.transaction():
        event_id = create_event(conn, slug, name)  # nested: savepoint inside this transaction
        set_event_admin_fields(conn, event_id, drive_folder_id, expires_at)
    return event_id


_ADMIN_E_COLS = ", ".join(f"e.{c.strip()}" for c in _EVENT_COLS.split(","))
_ADMIN_J_COLS = ", ".join(f"j.{c.strip()}" for c in _JOB_COLS.split(","))
_N_EVENT_COLS = len(_EVENT_COLS.split(","))


def list_admin_events(conn: psycopg.Connection, slug: str | None = None) -> list[AdminEvent]:
    """Events (newest first) with photo counts and latest import job, in ONE query."""
    where = "WHERE e.slug = %s" if slug is not None else ""
    reap_stale_import_jobs(conn)  # a dead job must read as failed, not as progress forever
    rows = conn.execute(
        f"SELECT {_ADMIN_E_COLS}, "
        "(SELECT count(*) FROM photos p WHERE p.event_id = e.id), "
        f"{_ADMIN_J_COLS} "
        "FROM events e "
        "LEFT JOIN LATERAL ("
        f"  SELECT {_JOB_COLS} FROM import_jobs WHERE event_id = e.id "
        "  ORDER BY created_at DESC, id LIMIT 1"
        ") j ON true "
        f"{where} ORDER BY e.created_at DESC, e.slug",
        (slug,) if slug is not None else (),
    ).fetchall()
    out = []
    for r in rows:
        job_row = r[_N_EVENT_COLS + 1 :]
        out.append(
            AdminEvent(
                event=_event(r[:_N_EVENT_COLS]),
                photo_count=r[_N_EVENT_COLS],
                job=_job(job_row) if job_row[0] is not None else None,
            )
        )
    return out


def fail_import_job(conn: psycopg.Connection, job_id: UUID, error: str) -> None:
    """Mark one still-active (queued/running) job failed; finished jobs are left alone."""
    with conn.transaction():
        conn.execute(
            "UPDATE import_jobs SET state = 'failed', error = %s, finished_at = now() "
            "WHERE id = %s AND state IN ('queued', 'running')",
            (error, job_id),
        )


def fail_active_import_jobs(conn: psycopg.Connection, event_id: UUID, error: str) -> int:
    """Mark every queued/running import job of the event failed. Returns how many."""
    with conn.transaction():
        cur = conn.execute(
            "UPDATE import_jobs SET state = 'failed', error = %s, finished_at = now() "
            "WHERE event_id = %s AND state IN ('queued', 'running')",
            (error, event_id),
        )
    return cur.rowcount

"""Events, photos and face vectors."""

from dataclasses import dataclass
from datetime import datetime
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


def _event(row) -> Event:
    return Event(id=row[0], slug=row[1], name=row[2], created_at=row[3])


def create_event(conn: psycopg.Connection, slug: str, name: str) -> UUID:
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO events (slug, name) VALUES (%s, %s) RETURNING id", (slug, name)
        ).fetchone()
    return row[0]


def get_event(conn: psycopg.Connection, slug: str) -> Event | None:
    row = conn.execute(
        "SELECT id, slug, name, created_at FROM events WHERE slug = %s", (slug,)
    ).fetchone()
    return _event(row) if row else None


def list_events(conn: psycopg.Connection) -> list[Event]:
    rows = conn.execute(
        "SELECT id, slug, name, created_at FROM events ORDER BY created_at, slug"
    ).fetchall()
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
) -> UUID | None:
    """Insert a photo and its faces atomically; None if (event_id, key) already exists."""
    literals = [to_literal(v) for v in vectors]  # validate before touching the DB
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO photos (event_id, key, thumb_key) VALUES (%s, %s, %s) "
            "ON CONFLICT (event_id, key) DO NOTHING RETURNING id",
            (event_id, key, thumb_key),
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

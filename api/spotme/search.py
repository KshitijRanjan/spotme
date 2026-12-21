"""Cosine-similarity face search, strictly scoped to one event."""

from dataclasses import dataclass
from uuid import UUID

import numpy as np
import psycopg

from spotme.vectors import to_literal

# The HNSW index is approximate and applies `WHERE event_id = ...` AFTER the index scan, so a
# small event sharing the index with big ones can lose rows (even all of them). pgvector >= 0.8
# iterative scan keeps scanning the index until enough rows pass the filter. `ef_search` is the
# per-pass candidate list; `max_scan_tuples` bounds the worst case.
EF_SEARCH = 200
MAX_SCAN_TUPLES = 100_000
FACE_FANOUT = 5


@dataclass(frozen=True)
class PhotoRef:
    id: UUID
    key: str
    thumb_key: str


def find_photos(
    conn: psycopg.Connection,
    event_id: UUID,
    vector: np.ndarray,
    threshold: float,
    limit: int = 2000,
) -> list[PhotoRef]:
    """Photos in `event_id` with a face whose cosine similarity to `vector` >= threshold.

    One entry per photo, sorted by id ascending; `limit` caps photos, not face rows.
    """
    literal = to_literal(vector)
    with conn.transaction():
        conn.execute("SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true)")
        conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(EF_SEARCH),))
        conn.execute(
            "SELECT set_config('hnsw.max_scan_tuples', %s, true)", (str(MAX_SCAN_TUPLES),)
        )
        # Inner query has ORDER BY ... LIMIT so the planner can use the HNSW index; the
        # threshold is applied outside it. Caps considered faces at FACE_FANOUT * limit.
        rows = conn.execute(
            "SELECT p.id, p.key, p.thumb_key FROM photos p WHERE p.event_id = %(e)s AND p.id IN ("
            "  SELECT n.photo_id FROM ("
            "    SELECT f.photo_id, 1 - (f.embedding <=> %(v)s::vector) AS sim FROM faces f"
            "    WHERE f.event_id = %(e)s ORDER BY f.embedding <=> %(v)s::vector LIMIT %(cap)s"
            "  ) n WHERE n.sim >= %(t)s"
            ") ORDER BY p.id LIMIT %(l)s",
            {"e": event_id, "v": literal, "t": threshold, "l": limit, "cap": limit * FACE_FANOUT},
        ).fetchall()
    return [PhotoRef(id=r[0], key=r[1], thumb_key=r[2]) for r in rows]

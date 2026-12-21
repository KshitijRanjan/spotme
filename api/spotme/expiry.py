"""Event expiry: the one "is this event over?" rule, and the purge job.

An event is over once `ended_at` is set or `expires_at <= now` (`expires_at` NULL: never
expires, e.g. CLI-created events). Guests then get 410 `{"error":"expired"}`.

Purge (daily, `spotme purge-expired`), per expired, not yet ended event:
1. fail its active import jobs (a running importer stops at its next per-file check);
2. delete the R2 prefix `events/<slug>/` - if this fails nothing else happens, the event stays
   un-ended and the next run retries;
3. in ONE transaction: lock the event row, delete its photos (faces cascade), set `ended_at`;
   `repo.add_photo` takes a share lock on the same row and refuses ended events, so an
   import file in flight can never re-add rows afterwards;
4. sweep the prefix again (an in-flight upload may have landed between 2 and 3).
Every run also re-sweeps the prefix of events ended within RESWEEP_WINDOW, so a failed
step-4 sweep or a failed importer cleanup is retried (an empty prefix costs one list call).
The `events` row is kept so the guest page can say "ended". Logs carry slug and exception
type only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from spotme import repo
from spotme.storage import Storage

log = logging.getLogger("spotme")

EVENT_EXPIRED = "Event expired."
RESWEEP_WINDOW = timedelta(days=7)


def _is_expired(event: repo.Event, now: datetime) -> bool:
    return event.ended_at is not None or (event.expires_at is not None and event.expires_at <= now)


@dataclass
class PurgeReport:
    purged: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    reswept: list[str] = field(default_factory=list)  # ended earlier, prefix swept again


def _purge_one(pool: Any, storage: Storage, event: repo.Event, now: datetime) -> None:
    prefix = f"events/{event.slug}/"
    with pool.connection() as conn:
        repo.fail_active_import_jobs(conn, event.id, EVENT_EXPIRED)
    storage.delete_prefix(prefix)  # raises: rows untouched, event stays un-ended
    with pool.connection() as conn:
        repo.purge_event_rows(conn, event.id, now)
    storage.delete_prefix(prefix)


def purge_expired_report(pool: Any, storage: Storage, now: datetime | None = None) -> PurgeReport:
    now = now or datetime.now(UTC)
    with pool.connection() as conn:
        events = repo.expired_events(conn, now)
        # fetched before this run marks anything ended: just-purged events are not in it
        ended = repo.recently_ended_events(conn, now - RESWEEP_WINDOW)
    report = PurgeReport()
    for event in events:
        try:
            _purge_one(pool, storage, event, now)
        except Exception as e:  # one failing event never stops the others
            log.error("purge: event %s failed (%s)", event.slug, type(e).__name__)
            report.failed.append(event.slug)
        else:
            log.info("purge: event %s purged", event.slug)
            report.purged.append(event.slug)
    for event in ended:
        try:
            storage.delete_prefix(f"events/{event.slug}/")
        except Exception as e:
            log.error("purge: re-sweep of event %s failed (%s)", event.slug, type(e).__name__)
            report.failed.append(event.slug)
        else:
            report.reswept.append(event.slug)
    return report


def purge_expired(pool: Any, storage: Storage, now: datetime | None = None) -> list[str]:
    """Purge every expired event; returns the slugs fully purged."""
    return purge_expired_report(pool, storage, now).purged

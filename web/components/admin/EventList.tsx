"use client";

import type { AdminEvent } from "@/lib/adminApi";
import EventCard, { type Note } from "./EventCard";
import styles from "./EventList.module.css";

type Props = {
  events: AdminEvent[];
  loaded: boolean;
  now: number;
  busySlugs: Set<string>;
  notes: Record<string, Note>;
  onShare: (e: AdminEvent) => void;
  onSync: (e: AdminEvent) => void;
  onExtend: (e: AdminEvent, days: number) => void;
  onDelete: (e: AdminEvent) => void;
};

export default function EventList({ events, loaded, now, busySlugs, notes, onShare, onSync, onExtend, onDelete }: Props) {
  if (!loaded) return <p className={styles.empty}>Loading events…</p>;
  if (events.length === 0) return <p className={styles.empty}>No events yet. Create your first one above.</p>;
  return (
    <ul className={styles.list} aria-label="Events">
      {events.map((e) => (
        <EventCard
          key={e.slug}
          event={e}
          now={now}
          busy={busySlugs.has(e.slug)}
          note={notes[e.slug]}
          onShare={() => onShare(e)}
          onSync={() => onSync(e)}
          onExtend={(d) => onExtend(e, d)}
          onDelete={() => onDelete(e)}
        />
      ))}
    </ul>
  );
}

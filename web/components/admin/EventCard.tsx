"use client";

import type { AdminEvent } from "@/lib/adminApi";
import ImportProgress from "./ImportProgress";
import styles from "./EventCard.module.css";

export type Note = { kind: "error" | "info"; text: string };

const DAY = 86_400_000;

export function isEnded(e: AdminEvent, now: number): boolean {
  if (e.endedAt) return true;
  if (e.expiresAt) {
    const t = Date.parse(e.expiresAt);
    return Number.isFinite(t) && t <= now;
  }
  return false;
}

export function expiryText(e: AdminEvent, now: number): string {
  if (isEnded(e, now)) return "Ended";
  if (!e.expiresAt) return "No expiry";
  const t = Date.parse(e.expiresAt);
  if (!Number.isFinite(t)) return "No expiry";
  const days = Math.ceil((t - now) / DAY);
  if (t - now < DAY) return "Expires today";
  return days === 1 ? "Expires in 1 day" : `Expires in ${days} days`;
}

type Chip = { label: string; tone: "busy" | "ok" | "bad" | "idle" };
export function chipOf(e: AdminEvent, now: number): Chip {
  if (isEnded(e, now)) return { label: "Ended", tone: "idle" };
  const s = e.import?.state;
  if (!s) return { label: "Not started", tone: "idle" };
  if (s === "queued" || s === "running") return { label: "Importing", tone: "busy" };
  if (s === "done") return { label: "Done", tone: "ok" };
  return { label: "Failed", tone: "bad" };
}

type Props = {
  event: AdminEvent;
  now: number;
  busy: boolean;
  note?: Note;
  onShare: () => void;
  onSync: () => void;
  onExtend: (days: number) => void;
  onDelete: () => void;
};

export default function EventCard({ event, now, busy, note, onShare, onSync, onExtend, onDelete }: Props) {
  const ended = isEnded(event, now);
  const running = event.import?.state === "queued" || event.import?.state === "running";
  const chip = chipOf(event, now);
  const titleId = `ev-${event.slug}`;
  return (
    <li>
      <article className={`card fade-up ${styles.card}`} aria-labelledby={titleId}>
        <div className={styles.head}>
          <h3 id={titleId} className={styles.name}>
            {event.name}
          </h3>
          <span className={`${styles.chip} ${styles[chip.tone]}`}>{chip.label}</span>
        </div>
        <p className={styles.meta}>
          {event.photoCount} {event.photoCount === 1 ? "photo" : "photos"} · {expiryText(event, now)}
        </p>
        {event.import && !ended && <ImportProgress info={event.import} />}
        {note && (
          <p className={note.kind === "error" ? styles.err : styles.info} role={note.kind === "error" ? "alert" : "status"}>
            {note.text}
          </p>
        )}
        <div className={styles.actions}>
          {!ended && (
            <button type="button" className="btn btn-secondary" onClick={onShare}>
              Share
            </button>
          )}
          {!ended && (
            <button type="button" className="btn btn-secondary" onClick={onSync} disabled={running || busy}>
              {event.import ? "Sync again" : "Start import"}
            </button>
          )}
          {!ended && (
            <button type="button" className="btn btn-secondary" onClick={() => onExtend(7)} disabled={busy} aria-label="Extend +7 days">
              +7 days
            </button>
          )}
          {!ended && (
            <button type="button" className="btn btn-secondary" onClick={() => onExtend(30)} disabled={busy} aria-label="Extend +30 days">
              +30 days
            </button>
          )}
          <button type="button" className={`btn btn-secondary ${styles.del}`} onClick={onDelete} disabled={busy}>
            Delete
          </button>
        </div>
      </article>
    </li>
  );
}

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AdminApiError,
  createEvent,
  deleteEvent,
  extendEvent,
  listEvents,
  syncEvent,
  type AdminEvent,
} from "@/lib/adminApi";
import { errorCopy } from "@/lib/adminCopy";
import { guestOrigin } from "@/lib/guestOrigin";
import { eventUrl } from "@/lib/qr";
import ShareDialog from "@/components/ShareDialog";
import ConfirmDialog from "./ConfirmDialog";
import EventForm, { type NewEvent } from "./EventForm";
import EventList from "./EventList";
import type { Note } from "./EventCard";
import styles from "./AdminApp.module.css";

export const POLL_MS = 3000;
export const BACKOFF_MS = 10_000;
export const BACKOFF_AFTER = 3;

const isActive = (e: AdminEvent) => e.import?.state === "queued" || e.import?.state === "running";
const codeOf = (e: unknown) => (e instanceof AdminApiError ? e.code : "unavailable");

export default function AdminApp() {
  const [events, setEvents] = useState<AdminEvent[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [listError, setListError] = useState("");
  const [now, setNow] = useState(() => Date.now());
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState("");
  const [flash, setFlash] = useState("");
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [notes, setNotes] = useState<Record<string, Note>>({});
  const [share, setShare] = useState<AdminEvent | null>(null);
  const [del, setDel] = useState<AdminEvent | null>(null);
  const [delBusy, setDelBusy] = useState(false);
  const [delError, setDelError] = useState("");

  const alive = useRef(true);
  const seq = useRef(0);
  const inflight = useRef<AbortController | null>(null);
  const creatingRef = useRef(false);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      inflight.current?.abort();
    };
  }, []);

  /** Fetch the list. `manual` supersedes an in-flight request; a poll skips when one is in flight. */
  const refresh = useCallback(async (manual: boolean): Promise<"ok" | "error" | "skipped"> => {
    if (!manual && inflight.current) return "skipped";
    inflight.current?.abort();
    const ctrl = new AbortController();
    inflight.current = ctrl;
    const mine = ++seq.current;
    try {
      const list = await listEvents(ctrl.signal);
      if (!alive.current || mine !== seq.current) return "skipped";
      setEvents(list);
      setLoaded(true);
      setListError("");
      setNow(Date.now());
      return "ok";
    } catch (e) {
      if (!alive.current || mine !== seq.current) return "skipped";
      setLoaded(true);
      setListError(errorCopy(codeOf(e)));
      return "error";
    } finally {
      if (inflight.current === ctrl) inflight.current = null;
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(() => refresh(true));
  }, [refresh]);

  const anyActive = events.some(isActive);
  useEffect(() => {
    if (!anyActive) return;
    let stopped = false;
    let errors = 0;
    let timer: ReturnType<typeof setTimeout>;
    const schedule = () => {
      timer = setTimeout(async () => {
        const r = await refresh(false);
        if (stopped) return;
        if (r === "error") errors += 1;
        else if (r === "ok") errors = 0;
        schedule();
      }, errors >= BACKOFF_AFTER ? BACKOFF_MS : POLL_MS);
    };
    schedule();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [anyActive, refresh]);

  const setNote = (slug: string, note?: Note) =>
    setNotes((n) => {
      const next = { ...n };
      if (note) next[slug] = note;
      else delete next[slug];
      return next;
    });
  const mark = (slug: string, on: boolean) =>
    setBusy((b) => {
      const next = new Set(b);
      if (on) next.add(slug);
      else next.delete(slug);
      return next;
    });

  const onCreate = async (v: NewEvent): Promise<boolean> => {
    if (creatingRef.current) return false;
    creatingRef.current = true;
    setCreating(true);
    setFormError("");
    setFlash("");
    let slug: string;
    let name: string;
    try {
      ({ slug, name } = await createEvent(v));
    } catch (e) {
      setFormError(errorCopy(codeOf(e)));
      creatingRef.current = false;
      setCreating(false);
      return false;
    }
    try {
      await syncEvent(slug);
      setNote(slug);
      setFlash(`Created “${name}”. The import has started.`);
    } catch (e) {
      setNote(slug, { kind: "error", text: `Event created, but the import didn't start. ${errorCopy(codeOf(e))}` });
      setFlash(`Created “${name}”.`);
    }
    await refresh(true);
    creatingRef.current = false;
    if (alive.current) setCreating(false);
    return true;
  };

  const act = async (e: AdminEvent, run: () => Promise<string | void>) => {
    mark(e.slug, true);
    setNote(e.slug);
    setFlash("");
    try {
      const msg = await run();
      if (msg) setNote(e.slug, { kind: "info", text: msg });
    } catch (err) {
      setNote(e.slug, { kind: "error", text: errorCopy(codeOf(err)) });
    }
    await refresh(true);
    if (alive.current) mark(e.slug, false);
  };

  const onSync = (e: AdminEvent) => act(e, async () => void (await syncEvent(e.slug)));
  const onExtend = (e: AdminEvent, days: number) =>
    act(e, async () => {
      await extendEvent(e.slug, days);
      return `Extended by ${days} days.`;
    });

  const confirmDelete = async () => {
    if (!del || delBusy) return;
    setDelBusy(true);
    setDelError("");
    try {
      await deleteEvent(del.slug);
    } catch (e) {
      if (codeOf(e) !== "not_found") {
        setDelError(errorCopy(codeOf(e)));
        setDelBusy(false);
        return;
      }
    }
    const name = del.name;
    setDel(null);
    setDelBusy(false);
    setNote(del.slug);
    setFlash(`Deleted “${name}”.`);
    await refresh(true);
  };

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1>SpotMe admin</h1>
        <p className={styles.sub}>Create an event from a Google Drive folder, then share its QR code.</p>
      </header>
      <EventForm busy={creating} error={formError} onSubmit={onCreate} />
      <p className={styles.flash} role="status" aria-live="polite">
        {flash}
      </p>
      <section aria-labelledby="events-h" className={styles.section}>
        <h2 id="events-h" className={styles.h2}>
          Events
        </h2>
        {listError && (
          <p className={styles.err} role="alert">
            {listError}
          </p>
        )}
        <EventList
          events={events}
          loaded={loaded}
          now={now}
          busySlugs={busy}
          notes={notes}
          onShare={setShare}
          onSync={onSync}
          onExtend={onExtend}
          onDelete={(e) => {
            setDelError("");
            setDel(e);
          }}
        />
      </section>
      {share && (
        <ShareDialog url={eventUrl(share.slug, guestOrigin())} name={share.name} onClose={() => setShare(null)} />
      )}
      {del && (
        <ConfirmDialog
          name={del.name}
          busy={delBusy}
          error={delError}
          onCancel={() => setDel(null)}
          onConfirm={confirmDelete}
        />
      )}
    </div>
  );
}

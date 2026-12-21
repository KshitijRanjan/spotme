"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, findMe, getEvent, warmUp, type EventInfo, type Photo } from "@/lib/api";
import EventEnded from "./EventEnded";
import EventNotFound from "./EventNotFound";
import Camera from "./Camera";
import DownloadAll from "./DownloadAll";
import ResultsGrid from "./ResultsGrid";
import ShareDialog from "./ShareDialog";
import { ErrorState, type ErrorStateCode } from "./states";
import { eventUrl } from "@/lib/qr";

type Phase =
  | { name: "idle" }
  | { name: "camera" }
  | { name: "scanning" }
  | { name: "results"; photos: Photo[] }
  | { name: "error"; code: ErrorStateCode };

type EventState =
  | { kind: "loading" }
  | { kind: "waking" }
  | { kind: "missing" }
  | { kind: "ended"; name?: string }
  | { kind: "down" }
  | { kind: "ok"; event: EventInfo };

const isExpired = (e: unknown) => e instanceof ApiError && e.code === "expired";

export default function EventView({ slug }: { slug: string }) {
  const [ev, setEv] = useState<EventState>({ kind: "loading" });
  const [phase, setPhase] = useState<Phase>({ name: "idle" });
  const [attempt, setAttempt] = useState(0);
  const [sharing, setSharing] = useState(false);
  // Selfie lives only in memory: never persisted, dropped on retake/unmount.
  const selfie = useRef<Blob | null>(null);

  useEffect(
    () => () => {
      selfie.current = null;
    },
    [],
  );

  useEffect(() => {
    void warmUp();
  }, []);

  useEffect(() => {
    let alive = true;
    getEvent(slug, { onWaking: () => alive && setEv({ kind: "waking" }) })
      .then((event) => alive && setEv(event ? { kind: "ok", event } : { kind: "missing" }))
      .catch((e) => alive && setEv(isExpired(e) ? { kind: "ended" } : { kind: "down" }));
    return () => {
      alive = false;
    };
  }, [slug, attempt]);

  const onCapture = useCallback(
    async (blob: Blob) => {
      selfie.current = blob;
      setPhase({ name: "scanning" });
      try {
        const photos = await findMe(slug, blob);
        selfie.current = null; // success: drop the selfie; kept only for retry after an error
        setPhase({ name: "results", photos });
      } catch (e) {
        if (isExpired(e)) {
          // The event expired while the page was open: drop the selfie, show the ended page.
          selfie.current = null;
          setSharing(false);
          setEv((cur) => ({ kind: "ended", name: cur.kind === "ok" ? cur.event.name : undefined }));
          return;
        }
        const code = e instanceof ApiError && e.code !== "expired" ? e.code : "unavailable";
        setPhase({ name: "error", code });
      }
    },
    [slug],
  );
  const retake = useCallback(() => {
    selfie.current = null;
    setPhase({ name: "camera" });
  }, []);
  const retry = useCallback(() => {
    if (selfie.current) void onCapture(selfie.current);
    else retake();
  }, [onCapture, retake]);

  if (ev.kind === "loading") return <p role="status">Loading…</p>;
  if (ev.kind === "waking") return <p role="status">Getting things ready…</p>;
  if (ev.kind === "missing") return <EventNotFound />;
  if (ev.kind === "ended") return <EventEnded name={ev.name} />;
  if (ev.kind === "down")
    return (
      <div className="stack">
        <h1>We&apos;re having trouble connecting</h1>
        <p>Please check your connection and try again.</p>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            setEv({ kind: "loading" });
            setAttempt((n) => n + 1);
          }}
        >
          Try again
        </button>
      </div>
    );

  return (
    <div className="stack">
      <h1>{ev.event.name}</h1>
      <div aria-live="polite" className="stack">
        {phase.name === "idle" && (
          <>
            <p>Take a quick selfie and we&apos;ll find the photos you&apos;re in.</p>
            <button type="button" className="btn btn-primary" onClick={() => setPhase({ name: "camera" })}>
              Find my photos
            </button>
          </>
        )}
        {phase.name === "camera" && <Camera onCapture={onCapture} />}
        {phase.name === "scanning" && (
          <p role="status" className="scanning">
            Scanning the gallery — this usually takes a few seconds…
          </p>
        )}
        {phase.name === "results" && <ResultsGrid photos={phase.photos} onRetake={retake} actions={<DownloadAll photos={phase.photos} />} />}
        {phase.name === "error" && <ErrorState code={phase.code} onRetake={retake} onRetry={retry} />}
      </div>
      <p className="privacy">Your selfie is processed instantly and never stored.</p>
      {(phase.name === "idle" || phase.name === "results" || phase.name === "error") && (
        <button type="button" className="btn btn-secondary" aria-label="Share this event" onClick={() => setSharing(true)}>
          Share
        </button>
      )}
      {sharing && <ShareDialog url={eventUrl(slug)} name={ev.event.name} onClose={() => setSharing(false)} />}
    </div>
  );
}

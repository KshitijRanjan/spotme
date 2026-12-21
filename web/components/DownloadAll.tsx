"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Photo } from "@/lib/api";
import { buildZip } from "@/lib/zip";
import styles from "./DownloadAll.module.css";

/** Browsers and phones run out of memory on huge in-memory ZIPs: cap each file. */
export const MAX_PHOTOS_PER_ZIP = 100;
/** iOS Safari can start the download after click() returns, so keep the blob URL alive a while. */
export const REVOKE_AFTER_MS = 30_000;

type Phase =
  | { name: "idle" }
  | { name: "building"; done: number; total: number }
  | { name: "error" };

export default function DownloadAll({ photos }: { photos: Photo[] }) {
  const parts = Math.max(1, Math.ceil(photos.length / MAX_PHOTOS_PER_ZIP));
  const [part, setPart] = useState(0); // next part to download (0-based)
  const [phase, setPhase] = useState<Phase>({ name: "idle" });
  const [note, setNote] = useState("");
  const building = useRef(false);
  const abort = useRef<AbortController | null>(null);
  const urls = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  useEffect(() => {
    const live = urls.current;
    return () => {
      abort.current?.abort();
      live.forEach((timer, url) => {
        clearTimeout(timer);
        URL.revokeObjectURL(url);
      });
      live.clear();
    };
  }, []);

  const current = Math.min(part, parts - 1);

  const save = useCallback((blob: Blob, filename: string) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    urls.current.set(
      url,
      setTimeout(() => {
        URL.revokeObjectURL(url);
        urls.current.delete(url);
      }, REVOKE_AFTER_MS),
    );
  }, []);

  const start = useCallback(async () => {
    if (building.current) return;
    building.current = true;
    const ctrl = new AbortController();
    abort.current = ctrl;
    const slice = photos.slice(current * MAX_PHOTOS_PER_ZIP, (current + 1) * MAX_PHOTOS_PER_ZIP);
    setNote("");
    setPhase({ name: "building", done: 0, total: slice.length });
    try {
      const { blob, failed } = await buildZip(
        slice,
        (done, total) => !ctrl.signal.aborted && setPhase({ name: "building", done, total }),
        fetch,
        { signal: ctrl.signal },
      );
      if (ctrl.signal.aborted) return;
      const name = parts === 1 ? "spotme-photos.zip" : `spotme-photos-part-${current + 1}-of-${parts}.zip`;
      save(blob, name);
      setPart(current + 1 >= parts ? 0 : current + 1);
      setNote(
        failed > 0
          ? `Downloaded. ${failed} photo${failed === 1 ? "" : "s"} couldn't be downloaded.`
          : "Downloaded",
      );
      setPhase({ name: "idle" });
    } catch (e) {
      if (ctrl.signal.aborted || (e instanceof DOMException && e.name === "AbortError")) return; // cancel() already reset the UI
      setPhase({ name: "error" });
    } finally {
      if (abort.current === ctrl) building.current = false;
    }
  }, [photos, current, parts, save]);

  const cancel = () => {
    abort.current?.abort();
    building.current = false;
    setPhase({ name: "idle" });
  };

  const label =
    parts === 1
      ? `Download all (${photos.length})`
      : current === 0
        ? `Download all (${photos.length}) in ${parts} parts`
        : `Download part ${current + 1} of ${parts}`;

  return (
    <div className={styles.root}>
      {phase.name === "error" ? (
        <>
          <p role="alert" className={styles.error}>
            Sorry, we couldn&apos;t download your photos. Check your connection and try again.
          </p>
          <button type="button" className="btn btn-primary" onClick={() => void start()}>
            Retry
          </button>
        </>
      ) : (
        <button type="button" className="btn btn-primary" disabled={phase.name === "building"} onClick={() => void start()}>
          {label}
        </button>
      )}
      {phase.name === "building" && (
        <div className={styles.progress}>
          <div
            role="progressbar"
            aria-label="Preparing download"
            aria-valuemin={0}
            aria-valuenow={phase.done}
            aria-valuemax={phase.total}
            className={styles.track}
          >
            <div className={styles.fill} style={{ width: `${phase.total ? (phase.done / phase.total) * 100 : 0}%` }} />
          </div>
          <p>
            Preparing {phase.done} of {phase.total}…
          </p>
          <button type="button" className="btn btn-secondary" onClick={cancel}>
            Cancel
          </button>
        </div>
      )}
      <p role="status" aria-live="polite" className={styles.note}>
        {note}
      </p>
    </div>
  );
}

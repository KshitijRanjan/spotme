"use client";

import { useEffect, useRef, useState } from "react";
import type { Photo } from "@/lib/api";
import styles from "./ResultsGrid.module.css";

type Props = { photos: Photo[]; index: number; onIndex: (i: number) => void; onClose: () => void };

/** Accessible modal viewer: focus moves in, is trapped, Esc closes, focus returns to the opener. */
export default function Lightbox({ photos, index, onIndex, onClose }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const photo = photos[index];

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    return () => {
      if (opener?.isConnected) opener.focus();
    };
  }, []);

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onClose();
    } else if (e.key === "ArrowRight" && index < photos.length - 1) onIndex(index + 1);
    else if (e.key === "ArrowLeft" && index > 0) onIndex(index - 1);
    else if (e.key === "Tab") {
      const f = Array.from(ref.current?.querySelectorAll<HTMLElement>("button:not(:disabled), a[href]") ?? []);
      if (!f.length) return;
      const first = f[0];
      const last = f[f.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !ref.current?.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || !ref.current?.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    }
  };

  const src = failed === photo.id ? photo.thumb_url : photo.url;
  return (
    <div className={styles.backdrop}>
      <div
        ref={ref}
        className={styles.lightbox}
        role="dialog"
        aria-modal="true"
        aria-label={`Photo ${index + 1} of ${photos.length}`}
        onKeyDown={onKeyDown}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          key={photo.id}
          className={styles.full}
          src={src}
          alt={`Photo ${index + 1} of ${photos.length}`}
          onError={() => setFailed(photo.id)}
        />
        <div className={styles.lbBar}>
          <button type="button" className="btn btn-secondary" disabled={index === 0} onClick={() => onIndex(index - 1)}>
            Previous
          </button>
          <a className="btn btn-primary" href={photo.url} download target="_blank" rel="noopener">
            Download
          </a>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={index === photos.length - 1}
            onClick={() => onIndex(index + 1)}
          >
            Next
          </button>
        </div>
        <button ref={closeRef} type="button" className={styles.close} aria-label="Close" onClick={onClose}>
          ×
        </button>
      </div>
    </div>
  );
}

"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Photo } from "@/lib/api";
import styles from "./ResultsGrid.module.css";

type Props = {
  photos: Photo[];
  index: number;
  onIndex: (i: number) => void;
  onClose: () => void;
  /** Focus target if the element that opened the lightbox no longer exists on close. */
  fallbackFocus?: () => HTMLElement | null;
};

const FOCUSABLE = "button:not(:disabled), a[href]";

/** Accessible modal viewer: focus moves in, is trapped, Esc closes, focus returns to the opener. */
export default function Lightbox({ photos, index, onIndex, onClose, fallbackFocus }: Props) {
  const backdropRef = useRef<HTMLDivElement>(null);
  const ref = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  // failed: 1 = original failed (show thumb), 2 = thumb failed too (placeholder)
  const [failed, setFailed] = useState<{ id: string; stage: 1 | 2 } | null>(null);
  const photo = photos[index];

  // Latest props for the document-level listener.
  const latest = useRef({ index, count: photos.length, onIndex, onClose });
  const fallback = useRef(fallbackFocus);
  useEffect(() => {
    latest.current = { index, count: photos.length, onIndex, onClose };
    fallback.current = fallbackFocus;
  });

  // Mount: move focus in, lock scroll, make the rest of the page inert; undo on cleanup.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const inerted: HTMLElement[] = [];
    for (const el of Array.from(document.body.children)) {
      if (el !== backdropRef.current && el instanceof HTMLElement && !el.hasAttribute("inert")) {
        el.setAttribute("inert", "");
        inerted.push(el);
      }
    }

    const onKey = (e: KeyboardEvent) => {
      const { index: i, count, onIndex: go, onClose: close } = latest.current;
      if (e.key === "Escape") {
        e.preventDefault();
        close();
      } else if (e.key === "ArrowRight" && i < count - 1) go(i + 1);
      else if (e.key === "ArrowLeft" && i > 0) go(i - 1);
      else if (e.key === "Tab") {
        const f = Array.from(ref.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);
        if (!f.length) return;
        const active = document.activeElement;
        const inside = !!ref.current?.contains(active);
        if (e.shiftKey && (active === f[0] || !inside)) {
          e.preventDefault();
          f[f.length - 1].focus();
        } else if (!e.shiftKey && (active === f[f.length - 1] || !inside)) {
          e.preventDefault();
          f[0].focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);

    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
      for (const el of inerted) el.removeAttribute("inert");
      if (opener?.isConnected) opener.focus();
      else fallback.current?.()?.focus();
    };
  }, []);

  // If the focused control just became disabled (end of the set) or focus was lost, keep it in the dialog.
  useEffect(() => {
    const active = document.activeElement;
    if (!ref.current?.contains(active) || (active instanceof HTMLButtonElement && active.disabled)) {
      closeRef.current?.focus();
    }
  }, [index]);

  const stage = failed?.id === photo.id ? failed.stage : 0;
  const label = `Photo ${index + 1} of ${photos.length}`;
  const content = (
    <div
      ref={backdropRef}
      className={styles.backdrop}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div ref={ref} className={styles.lightbox} role="dialog" aria-modal="true" aria-label={label}>
        {stage === 2 ? (
          <span className={`${styles.full} ${styles.placeholder}`} role="img" aria-label={label} data-testid="lightbox-placeholder" />
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={`${photo.id}-${stage}`}
            className={styles.full}
            src={stage === 1 ? photo.thumb_url : photo.url}
            alt={label}
            onError={() => setFailed({ id: photo.id, stage: stage === 0 ? 1 : 2 })}
          />
        )}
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
  return createPortal(content, document.body);
}

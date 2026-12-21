"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { qrPngBlob, qrSvg } from "@/lib/qr";
import styles from "./ShareDialog.module.css";

type Props = { url: string; name: string; onClose: () => void };

const FOCUSABLE = "button:not(:disabled), a[href]";
const COPIED_MS = 2000;
const REVOKE_AFTER_MS = 30_000;

function slugOf(url: string): string {
  const last = url.split(/[?#]/)[0].split("/").filter(Boolean).pop() ?? "event";
  try {
    return decodeURIComponent(last);
  } catch {
    return last;
  }
}

async function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.className = styles.hidden;
  ta.setAttribute("readonly", "");
  const prev = document.activeElement as HTMLElement | null;
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  ta.setSelectionRange(0, text.length); // iOS ignores select() alone
  try {
    if (!document.execCommand("copy")) throw new Error("copy failed");
  } finally {
    ta.remove();
    if (prev?.isConnected) prev.focus();
  }
}

/** Accessible modal: focus moves in, is trapped, Esc closes, focus returns to the opener. */
export default function ShareDialog({ url, name, onClose }: Props) {
  const backdropRef = useRef<HTMLDivElement>(null);
  const ref = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const [svg, setSvg] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const urls = useRef<string[]>([]);
  const latestClose = useRef(onClose);
  useEffect(() => {
    latestClose.current = onClose;
  });

  useEffect(() => {
    let alive = true;
    qrSvg(url)
      .then((s) => alive && setSvg(s))
      .catch(() => alive && setError("Couldn't draw the QR code."));
    return () => {
      alive = false;
    };
  }, [url]);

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
      if (e.key === "Escape") {
        e.preventDefault();
        latestClose.current();
      } else if (e.key === "Tab") {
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

    const pending = timers.current;
    const copyTimerRef = copyTimer;
    const blobUrls = urls.current;
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
      for (const el of inerted) el.removeAttribute("inert");
      pending.forEach(clearTimeout);
      clearTimeout(copyTimerRef.current);
      blobUrls.forEach((u) => URL.revokeObjectURL(u));
      if (opener?.isConnected) opener.focus();
    };
  }, []);

  const copy = async () => {
    setError("");
    try {
      await copyText(url);
      setStatus("Link copied");
      clearTimeout(copyTimer.current);
      copyTimer.current = setTimeout(() => setStatus(""), COPIED_MS);
    } catch {
      setError("Couldn't copy the link. Select and copy it manually.");
    }
  };

  const share = async () => {
    try {
      await navigator.share({ title: name, text: `Find your photos from ${name}`, url });
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError")) setError("Couldn't open the share sheet.");
    }
  };

  const download = async () => {
    if (!svg) return;
    setError("");
    try {
      const blob = await qrPngBlob(svg);
      const href = URL.createObjectURL(blob);
      urls.current.push(href);
      const a = document.createElement("a");
      a.href = href;
      a.download = `${slugOf(url)}-qr.png`;
      a.click();
      timers.current.push(setTimeout(() => URL.revokeObjectURL(href), REVOKE_AFTER_MS));
    } catch {
      setError("Couldn't save the QR code.");
    }
  };

  const canShare = typeof navigator.share === "function";
  const content = (
    <div
      ref={backdropRef}
      className={styles.backdrop}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div ref={ref} className={`card fade-up ${styles.dialog}`} role="dialog" aria-modal="true" aria-labelledby="share-title">
        <h2 id="share-title" className={styles.title}>
          Share this event
        </h2>
        <p className={styles.sub}>Scan to find your photos</p>
        <p className={styles.name}>{name}</p>
        {svg ? (
          // The markup comes only from our own qrSvg() call.
          <div className={styles.qr} role="img" aria-label={`QR code for ${name}`} dangerouslySetInnerHTML={{ __html: svg }} />
        ) : (
          <div className={`${styles.qr} ${styles.qrEmpty}`} aria-hidden="true" />
        )}
        <p className={styles.link}>{url}</p>
        <div className={styles.actions}>
          <button type="button" className="btn btn-primary" onClick={copy}>
            Copy link
          </button>
          {canShare && (
            <button type="button" className="btn btn-secondary" onClick={share}>
              Share…
            </button>
          )}
          <button type="button" className="btn btn-secondary" onClick={download} disabled={!svg}>
            Download QR
          </button>
          <button ref={closeRef} type="button" className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>
        <p className={styles.live} role="status" aria-live="polite">
          {status}
        </p>
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
      </div>
    </div>
  );
  return createPortal(content, document.body);
}

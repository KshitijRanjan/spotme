"use client";

import { useRef, useState, type ReactNode } from "react";
import type { Photo } from "@/lib/api";
import { PAGE_SIZE, paginate } from "@/lib/paginate";
import Lightbox from "./Lightbox";
import { EmptyState } from "./states";
import styles from "./ResultsGrid.module.css";

type Props = {
  photos: Photo[];
  onRetake: () => void;
  /** Header slot: Task 11 mounts <DownloadAll photos={photos} /> here. */
  actions?: ReactNode;
};

export default function ResultsGrid({ photos, onRetake, actions }: Props) {
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const [broken, setBroken] = useState<Set<string>>(new Set());
  const gridRef = useRef<HTMLDivElement>(null);

  if (photos.length === 0) return <EmptyState onRetake={onRetake} />;

  const { items, pages } = paginate(photos, page);
  const current = Math.min(page, pages);
  const offset = (current - 1) * PAGE_SIZE;

  const go = (p: number) => {
    setPage(p);
    gridRef.current?.focus({ preventScroll: true });
    gridRef.current?.scrollIntoView?.({ block: "start" });
  };

  return (
    <div className="stack">
      <div className={styles.header}>
        <h2 className={styles.count}>
          {photos.length} photo{photos.length === 1 ? "" : "s"} found
        </h2>
        <div className={styles.actions}>
          {actions}
          <button type="button" className="btn btn-secondary" onClick={onRetake}>
            Try another selfie
          </button>
        </div>
      </div>

      <div ref={gridRef} tabIndex={-1} className={styles.grid}>
        {items.map((p, i) => {
          const n = offset + i;
          const label = `Photo ${n + 1} of ${photos.length}`;
          return (
            <button
              key={p.id}
              type="button"
              className={styles.tile}
              aria-label={`Open ${label.toLowerCase()}`}
              onClick={() => setOpen(n)}
            >
              {broken.has(p.id) ? (
                <span className={styles.placeholder} data-testid={`thumb-placeholder-${p.id}`} aria-hidden="true" />
              ) : (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={p.thumb_url}
                  alt={label}
                  loading="lazy"
                  decoding="async"
                  onError={() => setBroken((s) => new Set(s).add(p.id))}
                />
              )}
            </button>
          );
        })}
      </div>

      {pages > 1 && (
        <nav className={styles.pager} aria-label="Pages">
          <button type="button" className="btn btn-secondary" disabled={current <= 1} onClick={() => go(current - 1)}>
            Previous
          </button>
          <p role="status" aria-live="polite">
            Page {current} of {pages}
          </p>
          <button type="button" className="btn btn-secondary" disabled={current >= pages} onClick={() => go(current + 1)}>
            Next
          </button>
        </nav>
      )}

      {open !== null && (
        <Lightbox
          photos={photos}
          index={open}
          onIndex={setOpen}
          onClose={() => {
            setPage(Math.floor(open / PAGE_SIZE) + 1);
            setOpen(null);
          }}
          fallbackFocus={() => gridRef.current}
        />
      )}
    </div>
  );
}

import type { ImportInfo } from "@/lib/adminApi";
import styles from "./ImportProgress.module.css";

export function importLabel(i: ImportInfo): string {
  let s = `Imported ${i.done} of ${i.total}`;
  if (i.failed > 0) s += `, ${i.failed} failed`;
  if (i.skipped > 0) s += `, ${i.skipped} skipped`;
  return s;
}

/** Import progress. Everything from the API (including `error`) is rendered as text. */
export default function ImportProgress({ info }: { info: ImportInfo }) {
  const active = info.state === "queued" || info.state === "running";
  if (info.total === 0 && info.state === "done") return null;

  const processed = info.done + info.skipped + info.failed;
  const showBar = info.total > 0 || active;
  const label = info.total > 0 ? importLabel(info) : info.state === "queued" ? "Waiting to start" : "Counting photos…";
  const pct = info.total > 0 ? Math.min(100, Math.round((processed / info.total) * 100)) : 0;

  return (
    <div className={styles.wrap}>
      {showBar && (
        <div
          className={styles.track}
          role="progressbar"
          aria-label="Import progress"
          aria-valuemin={0}
          aria-valuemax={info.total}
          aria-valuenow={info.total > 0 ? processed : undefined}
          aria-valuetext={label}
        >
          <div
            className={`${styles.fill} ${info.total === 0 ? styles.indeterminate : ""}`}
            style={info.total > 0 ? { width: `${pct}%` } : undefined}
          />
        </div>
      )}
      {info.total > 0 || active ? <p className={styles.label}>{label}</p> : null}
      {info.state === "failed" && (
        <p className={styles.error} role="alert">
          {info.error || "The import failed. Try syncing again."}
        </p>
      )}
    </div>
  );
}

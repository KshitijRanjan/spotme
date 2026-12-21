import { Zip, ZipPassThrough } from "fflate";
import type { Photo } from "./api";

export const DEFAULT_CONCURRENCY = 3;

export type ZipResult = { blob: Blob; failed: number };
export type ZipOptions = { concurrency?: number; signal?: AbortSignal };

export class ZipAllFailedError extends Error {
  constructor() {
    super("None of the photos could be downloaded.");
    this.name = "ZipAllFailedError";
  }
}

function abortError() {
  return new DOMException("The download was cancelled.", "AbortError");
}

/** Lower-cased file extension from the URL path (query/hash ignored); `jpg` when missing or odd. */
export function extFromUrl(url: string): string {
  const path = url.split(/[?#]/, 1)[0];
  const last = path.slice(path.lastIndexOf("/") + 1);
  const dot = last.lastIndexOf(".");
  const ext = dot > 0 ? last.slice(dot + 1).toLowerCase() : "";
  return /^[a-z0-9]{1,5}$/.test(ext) ? ext : "jpg";
}

const safeId = (id: string) => id.replace(/[^A-Za-z0-9_-]/g, "_");

/**
 * Fetch photos (default 3 at a time) and stream them into a store-only ZIP.
 * Entries follow input order. Failed fetches are skipped and counted.
 * Rejects with ZipAllFailedError if nothing could be fetched, AbortError on cancel.
 */
export async function buildZip(
  photos: Photo[],
  onProgress: (done: number, total: number) => void,
  fetchFn: typeof fetch = fetch,
  opts: ZipOptions = {},
): Promise<ZipResult> {
  const { signal } = opts;
  const concurrency = Math.max(1, opts.concurrency ?? DEFAULT_CONCURRENCY);
  const total = photos.length;
  const parts: BlobPart[] = [];
  let zipError: Error | null = null;

  const zip = new Zip((err, chunk) => {
    if (err) zipError = err;
    else parts.push(chunk as BlobPart);
  });

  const fetchOne = async (p: Photo): Promise<Uint8Array | null> => {
    try {
      const res = await fetchFn(p.url, { mode: "cors", credentials: "omit", signal });
      if (!res.ok) return null;
      return new Uint8Array(await res.arrayBuffer());
    } catch {
      if (signal?.aborted) throw abortError();
      return null;
    }
  };

  let done = 0;
  let failed = 0;
  // Process in windows of `concurrency`: at most that many bodies are held at once,
  // and writing each window in order keeps the entry order deterministic.
  for (let start = 0; start < total; start += concurrency) {
    if (signal?.aborted) throw abortError();
    const batch = photos.slice(start, start + concurrency);
    const results = await Promise.all(
      batch.map(async (p) => {
        const data = await fetchOne(p);
        done += 1;
        if (!data) failed += 1;
        onProgress(done, total);
        return data;
      }),
    );
    if (signal?.aborted) throw abortError();
    results.forEach((data, i) => {
      if (!data) return;
      const idx = start + i;
      const name = `${String(idx + 1).padStart(3, "0")}-${safeId(photos[idx].id)}.${extFromUrl(photos[idx].url)}`;
      const entry = new ZipPassThrough(name);
      zip.add(entry);
      entry.push(data, true);
    });
  }

  zip.end();
  if (zipError) throw zipError;
  if (total === 0 || failed === total) throw new ZipAllFailedError();
  return { blob: new Blob(parts, { type: "application/zip" }), failed };
}

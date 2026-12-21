export type Photo = { id: string; url: string; thumb_url: string };
export type EventInfo = { slug: string; name: string; expiresAt: string | null };
export type ApiErrorCode =
  | "no_face"
  | "bad_type"
  | "too_large"
  | "corrupt"
  | "rate_limited"
  | "unavailable"
  | "expired";

export class ApiError extends Error {
  code: ApiErrorCode;
  constructor(code: ApiErrorCode) {
    super(code);
    this.name = "ApiError";
    this.code = code;
  }
}

const TIMEOUT_MS = 60_000;
const DEFAULT_RETRY_S = 5;
const MAX_RETRY_S = 10;

type FetchFn = (input: string, init?: RequestInit) => Promise<Response>;
type Overrides = { fetchFn?: FetchFn; sleep?: (ms: number) => Promise<void>; baseUrl?: string };
let overrides: Overrides = {};

/** Test hook: inject fetch / sleep / base URL. Pass undefined values to reset. */
export function configure(o: Overrides) {
  overrides = { ...overrides, ...o };
}

function baseUrl() {
  return (
    overrides.baseUrl ?? process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000"
  ).replace(/\/+$/, "");
}
const doFetch: FetchFn = (u, i) => (overrides.fetchFn ?? fetch)(u, i);
const sleep = (ms: number) =>
  overrides.sleep ? overrides.sleep(ms) : new Promise<void>((r) => setTimeout(r, ms));

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    return await doFetch(`${baseUrl()}${path}`, { ...init, signal: ctrl.signal });
  } catch {
    throw new ApiError("unavailable");
  } finally {
    clearTimeout(timer);
  }
}

async function errorBody(res: Response): Promise<string | undefined> {
  try {
    const j = await res.json();
    return typeof j?.error === "string" ? j.error : undefined;
  } catch {
    return undefined;
  }
}

function mapError(status: number, code: string | undefined): ApiError {
  if (status === 410 && code === "expired") return new ApiError("expired");
  if (status === 429) return new ApiError("rate_limited");
  if (status === 422 && code === "no_face") return new ApiError("no_face");
  if (status === 400 && (code === "bad_type" || code === "too_large" || code === "corrupt"))
    return new ApiError(code);
  return new ApiError("unavailable");
}

function retryDelayMs(res: Response): number {
  // Retry-After may be 0, an HTTP-date, or garbage: anything that is not a
  // positive number of seconds falls back to the default 5s. Capped at 10s.
  const raw = Number(res.headers.get("Retry-After"));
  const s = Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_RETRY_S;
  return Math.min(s, MAX_RETRY_S) * 1000;
}

/**
 * Sends a request; on 503 (model still loading) waits Retry-After then retries
 * exactly once. A second 503 is `unavailable`.
 */
async function requestWithRetry(
  path: string,
  makeInit: () => RequestInit,
  onWaking?: () => void,
): Promise<Response> {
  let res = await request(path, makeInit());
  if (res.status === 503) {
    onWaking?.();
    await sleep(retryDelayMs(res));
    res = await request(path, makeInit());
    if (res.status === 503) throw new ApiError("unavailable");
  }
  return res;
}

export async function getEvent(
  slug: string,
  opts: { onWaking?: () => void } = {},
): Promise<EventInfo | null> {
  const res = await requestWithRetry(`/events/${encodeURIComponent(slug)}`, () => ({}), opts.onWaking);
  if (res.status === 404) return null;
  if (res.status === 410) throw new ApiError("expired");
  if (!res.ok) throw new ApiError("unavailable");
  try {
    const j = await res.json();
    return { slug: j.slug, name: j.name, expiresAt: typeof j.expires_at === "string" ? j.expires_at : null };
  } catch {
    throw new ApiError("unavailable");
  }
}

/** Wakes the API / model. Never throws. */
export async function warmUp(): Promise<void> {
  try {
    await request("/health");
  } catch {
    /* ignore */
  }
}

export async function findMe(slug: string, blob: Blob): Promise<Photo[]> {
  const res = await requestWithRetry(`/events/${encodeURIComponent(slug)}/find-me`, () => {
    const form = new FormData();
    form.append("file", blob, "selfie.jpg");
    return { method: "POST", body: form };
  });
  if (!res.ok) throw mapError(res.status, await errorBody(res));
  try {
    const j = await res.json();
    return j.photos as Photo[];
  } catch {
    throw new ApiError("unavailable");
  }
}

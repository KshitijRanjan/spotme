export type AdminErrorCode =
  | "bad_drive_link"
  | "invalid_request"
  | "import_running"
  | "expired"
  | "no_drive_folder"
  | "not_found"
  | "job_start_failed"
  | "job_runner_not_configured"
  | "storage_delete_failed"
  | "storage_not_configured"
  | "forbidden"
  | "admin_not_configured"
  | "unauthorized"
  | "unavailable";

const KNOWN = new Set<string>([
  "bad_drive_link",
  "invalid_request",
  "import_running",
  "expired",
  "no_drive_folder",
  "not_found",
  "job_start_failed",
  "job_runner_not_configured",
  "storage_delete_failed",
  "storage_not_configured",
  "forbidden",
  "admin_not_configured",
  "unauthorized",
]);

export class AdminApiError extends Error {
  code: AdminErrorCode;
  constructor(code: AdminErrorCode) {
    super(code);
    this.name = "AdminApiError";
    this.code = code;
  }
}

export type ImportState = "queued" | "running" | "done" | "failed";
export type ImportInfo = {
  state: ImportState;
  total: number;
  done: number;
  failed: number;
  skipped: number;
  error: string | null;
};
export type AdminEvent = {
  slug: string;
  name: string;
  photoCount: number;
  createdAt: string | null;
  expiresAt: string | null;
  endedAt: string | null;
  import: ImportInfo | null;
};

const TIMEOUT_MS = 30_000;
type FetchFn = (input: string, init?: RequestInit) => Promise<Response>;
let fetchOverride: FetchFn | undefined;

/** Test hook: inject fetch. Pass undefined to reset. */
export function configureAdmin(o: { fetchFn?: FetchFn }) {
  fetchOverride = o.fetchFn;
}

async function call(path: string, init: RequestInit = {}, signal?: AbortSignal): Promise<Response> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  const onAbort = () => ctrl.abort();
  signal?.addEventListener("abort", onAbort);
  try {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (init.body !== undefined) headers["Content-Type"] = "application/json";
    const res = await (fetchOverride ?? fetch)(path, {
      ...init,
      headers,
      credentials: "same-origin",
      cache: "no-store",
      // An expired Access session answers with a redirect to the Access login (another origin):
      // following it fails opaquely. Surface it instead as "not signed in".
      redirect: "manual",
      signal: ctrl.signal,
    });
    if (res.type === "opaqueredirect" || res.status === 0) throw new AdminApiError("forbidden");
    if (res.ok) return res;
    throw await toError(res);
  } catch (e) {
    if (e instanceof AdminApiError) throw e;
    throw new AdminApiError("unavailable");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
}

async function toError(res: Response): Promise<AdminApiError> {
  try {
    const j = await res.json();
    if (typeof j?.error === "string" && KNOWN.has(j.error)) return new AdminApiError(j.error as AdminErrorCode);
  } catch {
    /* fall through */
  }
  if (res.status === 401) return new AdminApiError("unauthorized");
  if (res.status === 403) return new AdminApiError("forbidden");
  return new AdminApiError("unavailable");
}

async function json(res: Response): Promise<Record<string, unknown>> {
  try {
    const j = await res.json();
    if (j && typeof j === "object") return j as Record<string, unknown>;
  } catch {
    /* fall through */
  }
  throw new AdminApiError("unavailable");
}

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const str = (v: unknown) => (typeof v === "string" ? v : null);
const STATES = new Set(["queued", "running", "done", "failed"]);

function parseEvent(raw: unknown): AdminEvent {
  const r = (raw ?? {}) as Record<string, unknown>;
  const i = r.import as Record<string, unknown> | null | undefined;
  const state = i && typeof i.state === "string" && STATES.has(i.state) ? (i.state as ImportState) : null;
  return {
    slug: String(r.slug ?? ""),
    name: String(r.name ?? ""),
    photoCount: num(r.photo_count),
    createdAt: str(r.created_at),
    expiresAt: str(r.expires_at),
    endedAt: str(r.ended_at),
    import:
      i && state
        ? { state, total: num(i.total), done: num(i.done), failed: num(i.failed), skipped: num(i.skipped), error: str(i.error) }
        : null,
  };
}

const ev = (slug: string) => `/api/events/${encodeURIComponent(slug)}`;

export async function listEvents(signal?: AbortSignal): Promise<AdminEvent[]> {
  const res = await call("/api/events", {}, signal);
  let j: unknown;
  try {
    j = await res.json();
  } catch {
    throw new AdminApiError("unavailable");
  }
  if (!Array.isArray(j)) throw new AdminApiError("unavailable");
  return j.map(parseEvent);
}

export async function createEvent(input: {
  name: string;
  driveUrl: string;
  expiresInDays: number;
}): Promise<{ slug: string; name: string; expiresAt: string | null }> {
  const res = await call("/api/events", {
    method: "POST",
    body: JSON.stringify({ name: input.name, drive_url: input.driveUrl, expires_in_days: input.expiresInDays }),
  });
  const j = await json(res);
  if (typeof j.slug !== "string") throw new AdminApiError("unavailable");
  return { slug: j.slug, name: String(j.name ?? ""), expiresAt: str(j.expires_at) };
}

export async function syncEvent(slug: string): Promise<{ jobId: string }> {
  const j = await json(await call(`${ev(slug)}/sync`, { method: "POST" }));
  return { jobId: String(j.job_id ?? "") };
}

export async function extendEvent(slug: string, days: number): Promise<{ expiresAt: string | null }> {
  const j = await json(await call(`${ev(slug)}/extend`, { method: "POST", body: JSON.stringify({ days }) }));
  return { expiresAt: str(j.expires_at) };
}

export async function deleteEvent(slug: string): Promise<void> {
  await call(ev(slug), { method: "DELETE" });
}

// SpotMe admin Worker (`spotme-admin`, config: wrangler.admin.jsonc).
//
// Serves the static export (same `out/` as the guest site) and proxies a fixed
// allow-list of `/api/*` routes to the Cloud Run admin API, adding the
// `X-Admin-Secret` header. It is the security boundary between the internet and
// the destructive admin API, so everything fails closed:
//   - missing configuration            -> 503 admin_not_configured (never proxies)
//   - no / invalid Cloudflare Access JWT -> 403 forbidden (signature verified
//     against the team's JWKS; iss, aud, exp, nbf, iat, email checked)
//   - anything outside the allow-list  -> 404 / 405, never forwarded
// Nothing is logged: no tokens, secrets or emails ever reach console output.

import type { CfRequestInit, Env, ExecutionContext } from "./types";

const SLUG_RE = /^[A-Za-z0-9_-]{1,64}$/;
const TEAM_DOMAIN_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com$/;
const MAX_REQUEST_BODY = 16 * 1024;
const MAX_RESPONSE_BODY = 1024 * 1024;
const MAX_TOKEN_LENGTH = 16 * 1024;
const UPSTREAM_TIMEOUT_MS = 25_000;
const JWKS_TIMEOUT_MS = 3_000;
const JWKS_TTL_MS = 10 * 60 * 1000;
const CLOCK_LEEWAY_S = 60;

// ---------------------------------------------------------------- responses

function jsonError(status: number, error: string, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify({ error }), {
    status,
    headers: {
      "content-type": "application/json",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      ...extra,
    },
  });
}

// ---------------------------------------------------------------- routing

type Route = { upstreamPath: string; methods: readonly string[] };

/** Exact allow-list. Upstream paths are built only from fixed strings and a validated slug. */
function matchRoute(pathname: string): Route | null {
  if (pathname === "/api/events") return { upstreamPath: "/admin/events", methods: ["GET", "POST"] };
  const parts = pathname.split("/"); // ["", "api", "events", slug, action?]
  if (parts[0] !== "" || parts[1] !== "api" || parts[2] !== "events") return null;
  const slug = parts[3];
  if (slug === undefined || !SLUG_RE.test(slug)) return null;
  if (parts.length === 4) return { upstreamPath: `/admin/events/${slug}`, methods: ["GET", "DELETE"] };
  if (parts.length === 5 && (parts[4] === "sync" || parts[4] === "extend")) {
    return { upstreamPath: `/admin/events/${slug}/${parts[4]}`, methods: ["POST"] };
  }
  return null;
}

/** Raw path of the request URL (before any further decoding), without query/fragment. */
function rawPath(url: string): string {
  const afterScheme = url.indexOf("//");
  const start = url.indexOf("/", afterScheme + 2);
  if (start < 0) return "/";
  const end = url.search(/[?#]/);
  return end < 0 || end < start ? url.slice(start) : url.slice(start, end);
}

/** Encoded characters, backslashes, empty or dot segments are never acceptable under /api. */
function isSuspiciousPath(path: string): boolean {
  return /[%\\]/.test(path) || path.includes("//") || /(^|\/)\.\.?(\/|$)/.test(path);
}

// ---------------------------------------------------------------- config

type Config = { apiBase: string; secret: string; teamDomain: string; aud: string };

function readConfig(env: Partial<Env> | undefined): Config | null {
  const str = (v: unknown) => (typeof v === "string" ? v.trim() : "");
  const apiBaseRaw = str(env?.API_BASE).replace(/\/+$/, "");
  const secret = typeof env?.ADMIN_SECRET === "string" ? env.ADMIN_SECRET : "";
  const teamDomain = str(env?.ACCESS_TEAM_DOMAIN)
    .replace(/^https:\/\//i, "")
    .replace(/\/+$/, "")
    .toLowerCase();
  const aud = str(env?.ACCESS_AUD);
  if (!apiBaseRaw || !secret.trim() || !teamDomain || !aud) return null;
  if (!TEAM_DOMAIN_RE.test(teamDomain)) return null;
  let base: URL;
  try {
    base = new URL(apiBaseRaw);
  } catch {
    return null;
  }
  if (base.protocol !== "https:" || base.search || base.hash || base.username || base.password) return null;
  if (base.pathname !== "/" && base.pathname !== "") return null;
  return { apiBase: base.origin, secret, teamDomain, aud };
}

// ---------------------------------------------------------------- base64url + JWT

const B64URL_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
const B64URL_LOOKUP: Record<string, number> = Object.fromEntries(
  [...B64URL_ALPHABET].map((c, i) => [c, i] as const),
);

/** Strict, hand-written base64url decoder (no padding allowed). Returns null on bad input. */
function b64urlDecode(input: string): Uint8Array<ArrayBuffer> | null {
  if (input.length % 4 === 1) return null;
  const out = new Uint8Array(Math.floor((input.length * 3) / 4));
  let buffer = 0;
  let bits = 0;
  let o = 0;
  for (const ch of input) {
    const v = B64URL_LOOKUP[ch];
    if (v === undefined) return null;
    buffer = (buffer << 6) | v;
    bits += 6;
    if (bits >= 8) {
      bits -= 8;
      out[o++] = (buffer >> bits) & 0xff;
    }
  }
  // leftover bits must be zero (canonical encoding)
  if (bits > 0 && (buffer & ((1 << bits) - 1)) !== 0) return null;
  return out.subarray(0, o);
}

function decodeJsonSegment(segment: string): Record<string, unknown> | null {
  const bytes = b64urlDecode(segment);
  if (!bytes) return null;
  try {
    const value: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

// JWKS cache, keyed by certs URL. Lives for the isolate's lifetime.
type JwksEntry = { fetchedAt: number; keys: Map<string, CryptoKey> };
const jwksCache = new Map<string, JwksEntry>();

async function fetchJwks(certsUrl: string): Promise<JwksEntry | null> {
  try {
    const init: CfRequestInit = {
      method: "GET",
      headers: { accept: "application/json" },
      redirect: "manual", // the Workers runtime rejects "error"; a 3xx is not res.ok, so still fails closed
      signal: AbortSignal.timeout(JWKS_TIMEOUT_MS),
      cf: { cacheTtl: 600, cacheEverything: true },
    };
    const res = await fetch(certsUrl, init);
    if (!res.ok) return null;
    const body: unknown = await res.json();
    const list = (body as { keys?: unknown })?.keys;
    if (!Array.isArray(list)) return null;
    const keys = new Map<string, CryptoKey>();
    for (const k of list as Array<Record<string, unknown>>) {
      if (!k || k.kty !== "RSA" || typeof k.kid !== "string" || !k.kid) continue;
      if (typeof k.n !== "string" || typeof k.e !== "string") continue;
      if (k.alg !== undefined && k.alg !== "RS256") continue;
      if (k.use !== undefined && k.use !== "sig") continue;
      try {
        const key = await crypto.subtle.importKey(
          "jwk",
          { kty: "RSA", n: k.n, e: k.e, alg: "RS256", ext: true },
          { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
          false,
          ["verify"],
        );
        keys.set(k.kid, key);
      } catch {
        // malformed key: skip it
      }
    }
    if (keys.size === 0) return null;
    const entry = { fetchedAt: Date.now(), keys };
    jwksCache.set(certsUrl, entry);
    return entry;
  } catch {
    return null; // network error / timeout / bad JSON: fail closed
  }
}

/** Key for `kid`: cached (10 min TTL), otherwise fetch; an unknown kid triggers at most one refetch. */
async function getVerifyKey(teamDomain: string, kid: string): Promise<CryptoKey | null> {
  const certsUrl = `https://${teamDomain}/cdn-cgi/access/certs`;
  let entry = jwksCache.get(certsUrl);
  let fetchedNow = false;
  if (!entry || Date.now() - entry.fetchedAt > JWKS_TTL_MS) {
    jwksCache.delete(certsUrl);
    entry = (await fetchJwks(certsUrl)) ?? undefined;
    fetchedNow = true;
  }
  const hit = entry?.keys.get(kid);
  if (hit) return hit;
  if (fetchedNow) return null;
  entry = (await fetchJwks(certsUrl)) ?? undefined;
  return entry?.keys.get(kid) ?? null;
}

async function verifyAccessJwt(token: string | null, cfg: Config): Promise<boolean> {
  if (!token || token.length > MAX_TOKEN_LENGTH) return false;
  const parts = token.split(".");
  if (parts.length !== 3 || parts.some((p) => p.length === 0)) return false;
  const [h, p, s] = parts;
  const header = decodeJsonSegment(h);
  const payload = decodeJsonSegment(p);
  const signature = b64urlDecode(s);
  if (!header || !payload || !signature) return false;
  if (header.alg !== "RS256") return false; // rejects none, HS*, ES*, ...
  if (typeof header.kid !== "string" || !header.kid) return false;
  if (header.crit !== undefined) return false;

  // Claims (cheap) before signature (needs JWKS).
  const nowS = Math.floor(Date.now() / 1000);
  if (payload.iss !== `https://${cfg.teamDomain}`) return false;
  const aud = payload.aud;
  const audOk = typeof aud === "string" ? aud === cfg.aud : Array.isArray(aud) && aud.includes(cfg.aud);
  if (!audOk) return false;
  if (typeof payload.exp !== "number" || !Number.isFinite(payload.exp) || payload.exp <= nowS) return false;
  if (payload.nbf !== undefined && (typeof payload.nbf !== "number" || payload.nbf > nowS + CLOCK_LEEWAY_S)) return false;
  if (typeof payload.iat !== "number" || payload.iat > nowS + CLOCK_LEEWAY_S) return false;
  if (typeof payload.email !== "string" || payload.email.trim() === "") return false;

  const key = await getVerifyKey(cfg.teamDomain, header.kid);
  if (!key) return false;
  try {
    return await crypto.subtle.verify(
      "RSASSA-PKCS1-v1_5",
      key,
      signature,
      new TextEncoder().encode(`${h}.${p}`),
    );
  } catch {
    return false;
  }
}

// ---------------------------------------------------------------- bodies

/** Reads a stream fully, or returns null as soon as it exceeds `limit` bytes. */
async function readCapped(stream: ReadableStream<Uint8Array> | null, limit: number): Promise<Uint8Array<ArrayBuffer> | null> {
  if (!stream) return new Uint8Array(0);
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > limit) {
      await reader.cancel().catch(() => {});
      return null;
    }
    chunks.push(value);
  }
  const out = new Uint8Array(total);
  let offset = 0;
  for (const c of chunks) {
    out.set(c, offset);
    offset += c.byteLength;
  }
  return out;
}

const NULL_BODY_STATUSES = new Set([101, 204, 205, 304]);

// ---------------------------------------------------------------- handler

async function handleApi(request: Request, env: Env): Promise<Response> {
  const cfg = readConfig(env);
  if (!cfg) return jsonError(503, "admin_not_configured");

  if (!(await verifyAccessJwt(request.headers.get("cf-access-jwt-assertion"), cfg))) {
    return jsonError(403, "forbidden");
  }

  const url = new URL(request.url);
  if (isSuspiciousPath(rawPath(request.url)) || isSuspiciousPath(url.pathname)) return jsonError(404, "not_found");
  const route = matchRoute(url.pathname);
  if (!route) return jsonError(404, "not_found");
  const method = request.method.toUpperCase();
  if (!route.methods.includes(method)) {
    return jsonError(405, "method_not_allowed", { allow: route.methods.join(", ") });
  }

  const headers = new Headers({ accept: "application/json", "x-admin-secret": cfg.secret });
  let body: Uint8Array<ArrayBuffer> | undefined;
  if (method === "POST") {
    const declared = request.headers.get("content-length");
    if (declared !== null) {
      if (!/^\d+$/.test(declared.trim())) return jsonError(400, "bad_request");
      if (Number(declared) > MAX_REQUEST_BODY) return jsonError(413, "payload_too_large");
    }
    const bytes = await readCapped(request.body, MAX_REQUEST_BODY);
    if (!bytes) return jsonError(413, "payload_too_large");
    const contentType = request.headers.get("content-type") ?? "";
    const isJson = contentType.toLowerCase().startsWith("application/json");
    if (bytes.byteLength > 0 && !isJson) return jsonError(415, "unsupported_media_type");
    if (isJson) headers.set("content-type", contentType);
    if (bytes.byteLength > 0) body = bytes;
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${cfg.apiBase}${route.upstreamPath}`, {
      method,
      headers,
      body,
      redirect: "manual",
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });
  } catch (err) {
    const name = (err as { name?: unknown } | null)?.name;
    if (name === "TimeoutError" || name === "AbortError") return jsonError(504, "upstream_timeout");
    return jsonError(502, "upstream_unavailable");
  }

  if (upstream.type === "opaqueredirect" || upstream.status < 200 || (upstream.status >= 300 && upstream.status < 400)) {
    await upstream.body?.cancel().catch(() => {});
    return jsonError(502, "bad_gateway");
  }

  const declaredLength = upstream.headers.get("content-length");
  if (declaredLength !== null && Number(declaredLength) > MAX_RESPONSE_BODY) {
    await upstream.body?.cancel().catch(() => {});
    return jsonError(502, "bad_gateway");
  }
  let responseBody: Uint8Array<ArrayBuffer> | null;
  try {
    responseBody = await readCapped(upstream.body, MAX_RESPONSE_BODY);
  } catch {
    return jsonError(502, "bad_gateway");
  }
  if (!responseBody) return jsonError(502, "bad_gateway");

  // Defence in depth: never let the secret travel back to the browser.
  if (new TextDecoder().decode(responseBody).includes(cfg.secret)) return jsonError(502, "bad_gateway");

  const upstreamType = upstream.headers.get("content-type");
  const contentType = !upstreamType
    ? "application/json"
    : upstreamType.toLowerCase().startsWith("application/json")
      ? upstreamType
      : "text/plain; charset=utf-8";
  if (contentType.includes(cfg.secret)) return jsonError(502, "bad_gateway");

  const nullBody = NULL_BODY_STATUSES.has(upstream.status);
  return new Response(nullBody ? null : responseBody, {
    status: upstream.status,
    headers: {
      "content-type": contentType,
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    },
  });
}

function isApiPath(pathname: string): boolean {
  return pathname === "/api" || pathname.startsWith("/api/");
}

const adminWorker = {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    void ctx;
    let pathname: string;
    try {
      pathname = new URL(request.url).pathname;
    } catch {
      return jsonError(400, "bad_request");
    }
    if (isApiPath(pathname) || isApiPath(rawPath(request.url))) {
      try {
        return await handleApi(request, env);
      } catch {
        return jsonError(500, "internal_error");
      }
    }
    const method = request.method.toUpperCase();
    if (method !== "GET" && method !== "HEAD") {
      return new Response("Method Not Allowed", {
        status: 405,
        headers: { allow: "GET, HEAD", "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
      });
    }
    return env.ASSETS.fetch(request);
  },
};

export default adminWorker;

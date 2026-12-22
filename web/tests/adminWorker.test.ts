// @vitest-environment node
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import worker from "../worker/admin-worker";
import type { Env, ExecutionContext, Fetcher } from "../worker/types";

const SECRET = "s3cr3t-admin-value-0123456789abcdef0123456789abcdef";
const AUD = "aud-tag-1234567890";
const API_BASE = "https://api.test.example";
const EMAIL = "owner@example.com";
const ORIGIN = "https://spotme-admin.example.workers.dev";

let domainCounter = 0;

// ---------- helpers: base64url + RS256 tokens ----------

function b64url(bytes: Uint8Array | string): string {
  const buf = typeof bytes === "string" ? Buffer.from(bytes, "utf8") : Buffer.from(bytes);
  return buf.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

type Jwk = JsonWebKey & { kid?: string };

type KeyPair = { kid: string; pair: CryptoKeyPair; jwk: JsonWebKey };

async function makeKey(kid: string): Promise<KeyPair> {
  const pair = (await crypto.subtle.generateKey(
    { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
    true,
    ["sign", "verify"],
  )) as CryptoKeyPair;
  const jwk = (await crypto.subtle.exportKey("jwk", pair.publicKey)) as JsonWebKey;
  return { kid, pair, jwk };
}

async function sign(
  key: KeyPair,
  payload: Record<string, unknown>,
  header: Record<string, unknown> = { alg: "RS256", kid: key.kid, typ: "JWT" },
): Promise<string> {
  const input = `${b64url(JSON.stringify(header))}.${b64url(JSON.stringify(payload))}`;
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key.pair.privateKey, new TextEncoder().encode(input));
  return `${input}.${b64url(new Uint8Array(sig))}`;
}

const now = () => Math.floor(Date.now() / 1000);

// ---------- fake world: JWKS + upstream + assets ----------

type Ctx = {
  env: Env;
  key: KeyPair;
  team: string;
  jwksCalls: number;
  jwksKeys: Jwk[];
  jwksFail: boolean;
  upstream: Array<{ url: string; init: RequestInit }>;
  upstreamResponse: () => Response | Promise<Response>;
  assets: Array<Request>;
  token: (overrides?: Record<string, unknown>) => Promise<string>;
};

let keyCache: KeyPair | null = null;
let otherKeyCache: KeyPair | null = null;
async function getKey() {
  keyCache ??= await makeKey("kid-main");
  return keyCache;
}
async function getOtherKey() {
  otherKeyCache ??= await makeKey("kid-other");
  return otherKeyCache;
}

async function setup(): Promise<Ctx> {
  const key = await getKey();
  domainCounter += 1;
  const team = `team${domainCounter}.cloudflareaccess.com`;
  const assetsFetcher: Fetcher = {
    fetch: async (input: Request | string) => {
      const req = typeof input === "string" ? new Request(input) : input;
      ctx.assets.push(req);
      return new Response("<html>asset</html>", { status: 200, headers: { "content-type": "text/html" } });
    },
  };
  const ctx: Ctx = {
    env: { ASSETS: assetsFetcher, API_BASE, ADMIN_SECRET: SECRET, ACCESS_TEAM_DOMAIN: team, ACCESS_AUD: AUD },
    key,
    team,
    jwksCalls: 0,
    jwksKeys: [{ ...key.jwk, kid: key.kid, alg: "RS256", use: "sig" }],
    jwksFail: false,
    upstream: [],
    upstreamResponse: () =>
      new Response(JSON.stringify({ events: [] }), {
        status: 200,
        headers: { "content-type": "application/json", "set-cookie": "a=b", "x-upstream": "1" },
      }),
    assets: [],
    token: async (overrides = {}) =>
      sign(key, {
        iss: `https://${team}`,
        aud: [AUD],
        email: EMAIL,
        sub: "user-1",
        iat: now() - 10,
        nbf: now() - 10,
        exp: now() + 600,
        ...overrides,
      }),
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request | string | URL, init: RequestInit = {}) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      // Behave like the Workers runtime, which (unlike Node) rejects redirect: "error".
      if (init.redirect !== undefined && init.redirect !== "follow" && init.redirect !== "manual") {
        throw new TypeError('Invalid redirect value. Use "follow" or "manual".');
      }
      if (url.endsWith("/cdn-cgi/access/certs")) {
        ctx.jwksCalls += 1;
        if (!url.startsWith(`https://${ctx.team}/`)) throw new Error("unexpected jwks host");
        if (ctx.jwksFail) throw new Error("network down");
        return new Response(JSON.stringify({ keys: ctx.jwksKeys }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.startsWith(API_BASE)) {
        ctx.upstream.push({ url, init });
        return ctx.upstreamResponse();
      }
      throw new Error(`unexpected fetch ${url}`);
    }),
  );
  return ctx;
}

const execCtx: ExecutionContext = { waitUntil: () => {}, passThroughOnException: () => {} };

async function call(ctx: Ctx, pathname: string, init: RequestInit & { token?: string | null } = {}) {
  const headers = new Headers(init.headers);
  const token = init.token === undefined ? await ctx.token() : init.token;
  if (token !== null) headers.set("cf-access-jwt-assertion", token);
  const req = new Request(`${ORIGIN}${pathname}`, { ...init, headers });
  return worker.fetch(req, ctx.env, execCtx);
}

let logSpies: Array<ReturnType<typeof vi.spyOn>> = [];

beforeEach(() => {
  logSpies = (["log", "info", "warn", "error", "debug"] as const).map((m) =>
    vi.spyOn(console, m).mockImplementation(() => {}),
  );
});

afterEach(() => {
  for (const spy of logSpies) {
    for (const args of spy.mock.calls) {
      const text = args.map((a: unknown) => (typeof a === "string" ? a : JSON.stringify(a))).join(" ");
      expect(text).not.toContain(SECRET);
      expect(text).not.toContain(EMAIL);
      expect(text).not.toMatch(/eyJ[A-Za-z0-9_-]{10,}/);
    }
    spy.mockRestore();
  }
  vi.unstubAllGlobals();
});

// ---------- proxying ----------

describe("admin worker proxy", () => {
  it("proxies a valid request to /admin/events with the secret and nothing else", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/api/events?x=1", {
      headers: {
        cookie: "CF_Authorization=abc",
        authorization: "Bearer x",
        "cf-access-client-id": "id",
        "x-forwarded-for": "1.2.3.4",
        "x-admin-secret": "attacker",
      },
    });
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ events: [] });
    expect(ctx.upstream).toHaveLength(1);
    const { url, init } = ctx.upstream[0];
    expect(url).toBe(`${API_BASE}/admin/events`);
    expect(init.method).toBe("GET");
    expect(init.redirect).toBe("manual");
    const h = new Headers(init.headers);
    expect(h.get("x-admin-secret")).toBe(SECRET);
    expect(h.get("accept")).toBe("application/json");
    expect([...h.keys()].sort()).toEqual(["accept", "x-admin-secret"]);
    expect(init.body ?? null).toBeNull();
  });

  it.each([
    ["GET", "/api/events", "/admin/events"],
    ["POST", "/api/events", "/admin/events"],
    ["GET", "/api/events/my-event_1", "/admin/events/my-event_1"],
    ["DELETE", "/api/events/my-event_1", "/admin/events/my-event_1"],
    ["POST", "/api/events/abc/sync", "/admin/events/abc/sync"],
    ["POST", "/api/events/abc/extend", "/admin/events/abc/extend"],
  ])("maps %s %s to %s", async (method, from, to) => {
    const ctx = await setup();
    const body = method === "POST" ? JSON.stringify({ name: "x" }) : undefined;
    const res = await call(ctx, from, {
      method,
      body,
      headers: body ? { "content-type": "application/json; charset=utf-8" } : {},
    });
    expect(res.status).toBe(200);
    expect(ctx.upstream).toHaveLength(1);
    expect(ctx.upstream[0].url).toBe(`${API_BASE}${to}`);
    expect(ctx.upstream[0].init.method).toBe(method);
    const h = new Headers(ctx.upstream[0].init.headers);
    if (body) {
      expect(h.get("content-type")).toBe("application/json; charset=utf-8");
      expect(new TextDecoder().decode(ctx.upstream[0].init.body as Uint8Array)).toBe(body);
    } else {
      expect(h.get("content-type")).toBeNull();
      expect(ctx.upstream[0].init.body ?? null).toBeNull();
    }
  });

  it("passes a 204 through with an empty body", async () => {
    const ctx = await setup();
    ctx.upstreamResponse = () => new Response(null, { status: 204 });
    const res = await call(ctx, "/api/events/abc", { method: "DELETE" });
    expect(res.status).toBe(204);
    expect(await res.text()).toBe("");
  });

  it("passes upstream 5xx through with no-store", async () => {
    const ctx = await setup();
    ctx.upstreamResponse = () =>
      new Response(JSON.stringify({ error: "boom" }), { status: 503, headers: { "content-type": "application/json" } });
    const res = await call(ctx, "/api/events");
    expect(res.status).toBe(503);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(await res.json()).toEqual({ error: "boom" });
  });

  it("builds a fresh response header set (whitelist + no-store)", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/api/events");
    expect([...res.headers.keys()].sort()).toEqual(["cache-control", "content-type", "x-content-type-options"]);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(res.headers.get("x-content-type-options")).toBe("nosniff");
    expect(res.headers.get("content-type")).toBe("application/json");
    expect(res.headers.get("set-cookie")).toBeNull();
    expect(res.headers.get("access-control-allow-origin")).toBeNull();
  });

  it("defaults content-type to application/json and never labels non-json as html", async () => {
    const ctx = await setup();
    // bytes body: a string body would make the Response constructor add text/plain
    ctx.upstreamResponse = () => new Response(new TextEncoder().encode(JSON.stringify({ ok: 1 })), { status: 200 });
    let res = await call(ctx, "/api/events");
    expect(res.headers.get("content-type")).toBe("application/json");
    ctx.upstreamResponse = () => new Response("<b>x</b>", { status: 200, headers: { "content-type": "text/html" } });
    res = await call(ctx, "/api/events");
    expect(res.headers.get("content-type")).toBe("text/plain; charset=utf-8");
  });
});

// ---------- routing allow-list ----------

describe("admin worker allow-list", () => {
  it.each([
    ["PUT", "/api/events", "GET, POST"],
    ["DELETE", "/api/events", "GET, POST"],
    ["PATCH", "/api/events/abc", "GET, DELETE"],
    ["POST", "/api/events/abc", "GET, DELETE"],
    ["GET", "/api/events/abc/sync", "POST"],
    ["DELETE", "/api/events/abc/extend", "POST"],
    ["OPTIONS", "/api/events", "GET, POST"],
    ["HEAD", "/api/events", "GET, POST"],
  ])("%s %s is 405 with allow header", async (method, p, allow) => {
    const ctx = await setup();
    const res = await call(ctx, p, { method });
    expect(res.status).toBe(405);
    expect(res.headers.get("allow")).toBe(allow);
    expect(res.headers.get("access-control-allow-origin")).toBeNull();
    expect(ctx.upstream).toHaveLength(0);
  });

  it.each([
    "/api",
    "/api/",
    "/api/health",
    "/api/events/",
    "/api/events/abc/",
    "/api/events/abc/photos",
    "/api/events/abc/sync/now",
    "/api/admin/events",
    "/api/events/" + "a".repeat(65),
    "/api/events/a.b",
    "/api/events/a%20b",
    "/api/events/%2e%2e",
    "/api/events/..%2fhealth",
    "/api/events/abc%2fsync",
    "/api/events/abc%2Fsync",
    "/api//events",
    "/api/events//abc",
    "/api/events/a\\b",
    "/api/events/%5c",
    "/api/Events",
  ])("%s is 404 and never forwarded", async (p) => {
    const ctx = await setup();
    const res = await call(ctx, p);
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ error: "not_found" });
    expect(ctx.upstream).toHaveLength(0);
  });

  it("dot segments never escape the fixed upstream prefix", async () => {
    const ctx = await setup();
    // URL parsing normalises these before the Worker sees them; whatever
    // they normalise to, upstream URLs are built only from the route table.
    for (const p of ["/api/events/../../admin/events", "/api/events/%2e%2e/%2e%2e/health", "/api/./events"]) {
      await call(ctx, p);
    }
    for (const u of ctx.upstream) {
      expect(u.url).toMatch(new RegExp(`^${API_BASE.replace(/\./g, "\\.")}/admin/events(/[A-Za-z0-9_-]{1,64}(/(sync|extend))?)?$`));
    }
  });

  it("drops the query string", async () => {
    const ctx = await setup();
    await call(ctx, "/api/events/abc?redirect=https://evil.example&x=../../");
    expect(ctx.upstream[0].url).toBe(`${API_BASE}/admin/events/abc`);
  });
});

// ---------- authentication ----------

describe("admin worker access jwt", () => {
  it("missing token is 403", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/api/events", { token: null });
    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ error: "forbidden" });
    expect(ctx.upstream).toHaveLength(0);
  });

  it("garbage tokens are 403", async () => {
    const ctx = await setup();
    for (const t of ["", "abc", "a.b", "a.b.c", "....", "eyJ.eyJ.", "x".repeat(20000)]) {
      const res = await call(ctx, "/api/events", { token: t });
      expect(res.status).toBe(403);
    }
    expect(ctx.upstream).toHaveLength(0);
  });

  it("expired token is 403", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/api/events", { token: await ctx.token({ exp: now() - 5 }) });
    expect(res.status).toBe(403);
  });

  it("missing exp is 403", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/api/events", { token: await ctx.token({ exp: undefined }) });
    expect(res.status).toBe(403);
  });

  it("nbf / iat in the future beyond leeway is 403, within leeway is ok", async () => {
    const ctx = await setup();
    expect((await call(ctx, "/api/events", { token: await ctx.token({ nbf: now() + 300 }) })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: await ctx.token({ iat: now() + 300 }) })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: await ctx.token({ nbf: now() + 30, iat: now() + 30 }) })).status).toBe(200);
  });

  it("wrong aud is 403; string aud is accepted", async () => {
    const ctx = await setup();
    expect((await call(ctx, "/api/events", { token: await ctx.token({ aud: ["other"] }) })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: await ctx.token({ aud: "other" }) })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: await ctx.token({ aud: undefined }) })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: await ctx.token({ aud: AUD }) })).status).toBe(200);
  });

  it("wrong iss is 403", async () => {
    const ctx = await setup();
    for (const iss of ["https://evil.cloudflareaccess.com", ctx.team, `https://${ctx.team}/`, undefined]) {
      expect((await call(ctx, "/api/events", { token: await ctx.token({ iss }) })).status).toBe(403);
    }
  });

  it("missing or empty email is 403", async () => {
    const ctx = await setup();
    expect((await call(ctx, "/api/events", { token: await ctx.token({ email: undefined }) })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: await ctx.token({ email: "" }) })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: await ctx.token({ email: 42 }) })).status).toBe(403);
  });

  it("alg none is rejected", async () => {
    const ctx = await setup();
    const payload = { iss: `https://${ctx.team}`, aud: AUD, email: EMAIL, iat: now(), exp: now() + 600 };
    const t = `${b64url(JSON.stringify({ alg: "none", kid: ctx.key.kid }))}.${b64url(JSON.stringify(payload))}.`;
    expect((await call(ctx, "/api/events", { token: t })).status).toBe(403);
    const t2 = await sign(ctx.key, payload, { alg: "none", kid: ctx.key.kid });
    expect((await call(ctx, "/api/events", { token: t2 })).status).toBe(403);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("HS256 signed with the public key material is rejected", async () => {
    const ctx = await setup();
    const payload = { iss: `https://${ctx.team}`, aud: AUD, email: EMAIL, iat: now(), exp: now() + 600 };
    const input = `${b64url(JSON.stringify({ alg: "HS256", kid: ctx.key.kid }))}.${b64url(JSON.stringify(payload))}`;
    const hmacKey = await crypto.subtle.importKey(
      "raw",
      new TextEncoder().encode(JSON.stringify(ctx.key.jwk)),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    const sig = await crypto.subtle.sign("HMAC", hmacKey, new TextEncoder().encode(input));
    const t = `${input}.${b64url(new Uint8Array(sig))}`;
    expect((await call(ctx, "/api/events", { token: t })).status).toBe(403);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("bad signature is rejected", async () => {
    const ctx = await setup();
    const good = await ctx.token();
    const [h, p] = good.split(".");
    const tamperedPayload = b64url(
      JSON.stringify({ iss: `https://${ctx.team}`, aud: AUD, email: "attacker@example.com", iat: now(), exp: now() + 600 }),
    );
    expect((await call(ctx, "/api/events", { token: `${h}.${tamperedPayload}.${good.split(".")[2]}` })).status).toBe(403);
    expect((await call(ctx, "/api/events", { token: `${h}.${p}.${b64url(new Uint8Array(256))}` })).status).toBe(403);
    // signed by a different key that claims the trusted kid
    const other = await getOtherKey();
    const forged = await sign(
      other,
      { iss: `https://${ctx.team}`, aud: AUD, email: EMAIL, iat: now(), exp: now() + 600 },
      { alg: "RS256", kid: ctx.key.kid },
    );
    expect((await call(ctx, "/api/events", { token: forged })).status).toBe(403);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("caches the JWKS between requests", async () => {
    const ctx = await setup();
    expect((await call(ctx, "/api/events")).status).toBe(200);
    expect((await call(ctx, "/api/events")).status).toBe(200);
    expect(ctx.jwksCalls).toBe(1);
  });

  it("unknown kid triggers exactly one JWKS refetch, then 403", async () => {
    const ctx = await setup();
    expect((await call(ctx, "/api/events")).status).toBe(200);
    expect(ctx.jwksCalls).toBe(1);
    const other = await getOtherKey();
    const t = await sign(other, { iss: `https://${ctx.team}`, aud: AUD, email: EMAIL, iat: now(), exp: now() + 600 });
    expect((await call(ctx, "/api/events", { token: t })).status).toBe(403);
    expect(ctx.jwksCalls).toBe(2);
  });

  it("unknown kid that appears after a key rotation is accepted after the refetch", async () => {
    const ctx = await setup();
    expect((await call(ctx, "/api/events")).status).toBe(200);
    const other = await getOtherKey();
    ctx.jwksKeys = [...ctx.jwksKeys, { ...other.jwk, kid: other.kid }];
    const t = await sign(other, { iss: `https://${ctx.team}`, aud: AUD, email: EMAIL, iat: now(), exp: now() + 600 });
    expect((await call(ctx, "/api/events", { token: t })).status).toBe(200);
    expect(ctx.jwksCalls).toBe(2);
  });

  it("JWKS fetch failure fails closed with 403, no throw", async () => {
    const ctx = await setup();
    ctx.jwksFail = true;
    const res = await call(ctx, "/api/events");
    expect(res.status).toBe(403);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("JWKS with non-RSA or malformed keys fails closed", async () => {
    const ctx = await setup();
    ctx.jwksKeys = [
      { kty: "oct", kid: ctx.key.kid, k: "AAAA" },
      { kty: "RSA", kid: ctx.key.kid },
    ];
    expect((await call(ctx, "/api/events")).status).toBe(403);
  });

  it("fetches the JWKS from the configured team domain with a timeout", async () => {
    const ctx = await setup();
    await call(ctx, "/api/events");
    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    const jwksCall = fetchMock.mock.calls.find((c) => String(c[0]).endsWith("/cdn-cgi/access/certs"));
    expect(String(jwksCall?.[0])).toBe(`https://${ctx.team}/cdn-cgi/access/certs`);
    expect((jwksCall?.[1] as RequestInit).signal).toBeInstanceOf(AbortSignal);
  });
});

// ---------- configuration ----------

describe("admin worker configuration", () => {
  it.each(["ACCESS_TEAM_DOMAIN", "ACCESS_AUD", "ADMIN_SECRET", "API_BASE"] as const)(
    "empty %s gives 503 and never proxies",
    async (name) => {
      const ctx = await setup();
      ctx.env = { ...ctx.env, [name]: "" };
      const res = await call(ctx, "/api/events");
      expect(res.status).toBe(503);
      expect(await res.json()).toEqual({ error: "admin_not_configured" });
      expect(ctx.upstream).toHaveLength(0);
      expect(ctx.jwksCalls).toBe(0);
    },
  );

  it("missing vars entirely gives 503", async () => {
    const ctx = await setup();
    const res = await worker.fetch(new Request(`${ORIGIN}/api/events`), { ASSETS: ctx.env.ASSETS } as unknown as Env, execCtx);
    expect(res.status).toBe(503);
  });

  it("non-https API_BASE or a bad team domain gives 503", async () => {
    const ctx = await setup();
    ctx.env = { ...ctx.env, API_BASE: "http://api.test.example" };
    expect((await call(ctx, "/api/events")).status).toBe(503);
    ctx.env = { ...ctx.env, API_BASE, ACCESS_TEAM_DOMAIN: "evil.example.com/x" };
    expect((await call(ctx, "/api/events")).status).toBe(503);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("accepts a team domain pasted with https:// and a trailing slash", async () => {
    const ctx = await setup();
    ctx.env = { ...ctx.env, ACCESS_TEAM_DOMAIN: `https://${ctx.team}/` };
    expect((await call(ctx, "/api/events")).status).toBe(200);
  });

  it("API_BASE with a trailing slash maps cleanly", async () => {
    const ctx = await setup();
    ctx.env = { ...ctx.env, API_BASE: `${API_BASE}/` };
    await call(ctx, "/api/events");
    expect(ctx.upstream[0].url).toBe(`${API_BASE}/admin/events`);
  });
});

// ---------- bodies, upstream failures ----------

describe("admin worker bodies and upstream failures", () => {
  it("rejects a body over 16 KiB with 413 (content-length)", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/api/events", {
      method: "POST",
      body: JSON.stringify({ name: "x".repeat(17 * 1024) }),
      headers: { "content-type": "application/json" },
    });
    expect(res.status).toBe(413);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("rejects a streamed body over 16 KiB with 413 even without content-length", async () => {
    const ctx = await setup();
    const chunk = new TextEncoder().encode("x".repeat(4096));
    let sent = 0;
    const stream = new ReadableStream<Uint8Array>({
      pull(c) {
        if (sent >= 10) return c.close();
        sent += 1;
        c.enqueue(chunk);
      },
    });
    const res = await call(ctx, "/api/events", {
      method: "POST",
      body: stream,
      headers: { "content-type": "application/json" },
      duplex: "half",
    } as RequestInit);
    expect(res.status).toBe(413);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("a body of exactly 16 KiB is forwarded", async () => {
    const ctx = await setup();
    const body = `{"n":"${"x".repeat(16 * 1024 - 8)}"}`;
    expect(body.length).toBe(16 * 1024);
    const res = await call(ctx, "/api/events", { method: "POST", body, headers: { "content-type": "application/json" } });
    expect(res.status).toBe(200);
  });

  it("non-json POST body is 415", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/api/events", { method: "POST", body: "a=b", headers: { "content-type": "text/plain" } });
    expect(res.status).toBe(415);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("upstream 3xx becomes 502", async () => {
    const ctx = await setup();
    for (const status of [301, 302, 307, 308]) {
      ctx.upstreamResponse = () => new Response(null, { status, headers: { location: "https://evil.example/" } });
      const res = await call(ctx, "/api/events");
      expect(res.status).toBe(502);
      expect(res.headers.get("location")).toBeNull();
    }
  });

  it("upstream timeout becomes 504", async () => {
    const ctx = await setup();
    ctx.upstreamResponse = () => {
      throw new DOMException("The operation timed out.", "TimeoutError");
    };
    const res = await call(ctx, "/api/events");
    expect(res.status).toBe(504);
    expect(await res.json()).toEqual({ error: "upstream_timeout" });
  });

  it("upstream timeout signal is set on the upstream fetch", async () => {
    const ctx = await setup();
    await call(ctx, "/api/events");
    expect(ctx.upstream[0].init.signal).toBeInstanceOf(AbortSignal);
  });

  it("upstream network error becomes 502", async () => {
    const ctx = await setup();
    ctx.upstreamResponse = () => {
      throw new TypeError("fetch failed");
    };
    const res = await call(ctx, "/api/events");
    expect(res.status).toBe(502);
  });

  it("upstream body over 1 MiB becomes 502", async () => {
    const ctx = await setup();
    ctx.upstreamResponse = () =>
      new Response("x".repeat(1024 * 1024 + 1), { status: 200, headers: { "content-type": "application/json" } });
    const res = await call(ctx, "/api/events");
    expect(res.status).toBe(502);
  });

  it("upstream body echoing the secret becomes 502 and the secret never reaches the client", async () => {
    const ctx = await setup();
    ctx.upstreamResponse = () =>
      new Response(JSON.stringify({ debug: `header was ${SECRET}` }), {
        status: 400,
        headers: { "content-type": "application/json", "x-admin-secret": SECRET },
      });
    const res = await call(ctx, "/api/events");
    expect(res.status).toBe(502);
    const text = await res.text();
    expect(text).not.toContain(SECRET);
    for (const [, v] of res.headers) expect(v).not.toContain(SECRET);
  });

  it("the secret never appears in any normal response", async () => {
    const ctx = await setup();
    for (const p of ["/api/events", "/api/nope", "/api/events/abc/sync"]) {
      const res = await call(ctx, p);
      expect(await res.text()).not.toContain(SECRET);
      for (const [, v] of res.headers) expect(v).not.toContain(SECRET);
    }
  });
});

// ---------- assets ----------

describe("admin worker assets", () => {
  it.each(["/", "/admin", "/admin/", "/e/abc", "/apix", "/fonts/a.woff2"])("GET %s goes to ASSETS unchanged", async (p) => {
    const ctx = await setup();
    const res = await call(ctx, p, { token: null });
    expect(res.status).toBe(200);
    expect(await res.text()).toBe("<html>asset</html>");
    expect(ctx.assets).toHaveLength(1);
    expect(new URL(ctx.assets[0].url).pathname).toBe(p);
    expect(ctx.upstream).toHaveLength(0);
  });

  it("non-GET/HEAD to assets is 405", async () => {
    const ctx = await setup();
    for (const method of ["POST", "PUT", "DELETE", "OPTIONS"]) {
      const res = await call(ctx, "/admin", { method, token: null });
      expect(res.status).toBe(405);
      expect(res.headers.get("allow")).toBe("GET, HEAD");
    }
    expect(ctx.assets).toHaveLength(0);
  });

  it("HEAD to assets is allowed", async () => {
    const ctx = await setup();
    const res = await call(ctx, "/admin", { method: "HEAD", token: null });
    expect(res.status).toBe(200);
  });
});

// ---------- static export guard ----------

describe("static export never contains the admin secret header", () => {
  const out = path.resolve(import.meta.dirname, "..", "out");
  it.skipIf(!existsSync(out))("web/out has no X-Admin-Secret string", () => {
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const full = path.join(dir, name);
        if (statSync(full).isDirectory()) walk(full);
        else if (readFileSync(full).toString("latin1").toLowerCase().includes("x-admin-secret")) hits.push(full);
      }
    };
    walk(out);
    expect(hits).toEqual([]);
  });
});

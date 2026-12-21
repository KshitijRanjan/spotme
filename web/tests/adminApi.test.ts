import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  AdminApiError,
  configureAdmin,
  createEvent,
  deleteEvent,
  extendEvent,
  listEvents,
  syncEvent,
} from "@/lib/adminApi";
import { guestOrigin } from "@/lib/guestOrigin";

const j = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

afterEach(() => {
  configureAdmin({ fetchFn: undefined });
  vi.unstubAllEnvs();
});

describe("adminApi requests", () => {
  it("create posts JSON to same-origin /api/events with no query", async () => {
    const fetchFn = vi.fn().mockResolvedValue(j({ slug: "a-1", name: "A", expires_at: "2027-01-01T00:00:00Z" }, 201));
    configureAdmin({ fetchFn });
    const r = await createEvent({ name: "A", driveUrl: "https://drive.google.com/drive/folders/x", expiresInDays: 30 });
    expect(r).toEqual({ slug: "a-1", name: "A", expiresAt: "2027-01-01T00:00:00Z" });
    const [path, init] = fetchFn.mock.calls[0];
    expect(path).toBe("/api/events");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({
      name: "A",
      drive_url: "https://drive.google.com/drive/folders/x",
      expires_in_days: 30,
    });
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(init.credentials).toBe("same-origin");
    expect(init.cache).toBe("no-store");
    expect(init.redirect).toBe("manual");
    expect(path).not.toContain("?");
  });

  it("list, sync, extend, delete use the proxy paths", async () => {
    const fetchFn = vi
      .fn()
      .mockResolvedValueOnce(j([]))
      .mockResolvedValueOnce(j({ job_id: "j1" }, 202))
      .mockResolvedValueOnce(j({ expires_at: "2027-02-01T00:00:00Z" }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    configureAdmin({ fetchFn });
    expect(await listEvents()).toEqual([]);
    expect(await syncEvent("a b")).toEqual({ jobId: "j1" });
    expect(await extendEvent("a b", 7)).toEqual({ expiresAt: "2027-02-01T00:00:00Z" });
    await expect(deleteEvent("a b")).resolves.toBeUndefined();
    expect(fetchFn.mock.calls.map(([p, i]) => `${i.method ?? "GET"} ${p}`)).toEqual([
      "GET /api/events",
      "POST /api/events/a%20b/sync",
      "POST /api/events/a%20b/extend",
      "DELETE /api/events/a%20b",
    ]);
    expect(JSON.parse(fetchFn.mock.calls[2][1].body)).toEqual({ days: 7 });
    expect(fetchFn.mock.calls[1][1].headers["Content-Type"]).toBeUndefined();
  });

  it("parses list items into camelCase with import info", async () => {
    configureAdmin({
      fetchFn: vi.fn().mockResolvedValue(
        j([
          {
            slug: "s",
            name: "N",
            photo_count: 3,
            created_at: "c",
            expires_at: "e",
            ended_at: null,
            import: { state: "running", total: 10, done: 4, failed: 1, skipped: 2, error: null },
          },
          { slug: "t", name: "T", photo_count: 0, created_at: "c", expires_at: "e", ended_at: null, import: null },
        ]),
      ),
    });
    const [a, b] = await listEvents();
    expect(a.photoCount).toBe(3);
    expect(a.import).toEqual({ state: "running", total: 10, done: 4, failed: 1, skipped: 2, error: null });
    expect(b.import).toBeNull();
  });
});

describe("adminApi errors", () => {
  it.each([
    ["bad_drive_link", 400],
    ["import_running", 409],
    ["expired", 410],
    ["no_drive_folder", 409],
    ["forbidden", 403],
    ["admin_not_configured", 404],
    ["storage_delete_failed", 502],
  ])("maps error body %s", async (code, status) => {
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(j({ error: code }, status)) });
    await expect(syncEvent("x")).rejects.toMatchObject({ name: "AdminApiError", code });
  });

  it("unknown or non-JSON errors become unavailable; bare 401/403 map by status", async () => {
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(j({ error: "weird" }, 500)) });
    await expect(listEvents()).rejects.toMatchObject({ code: "unavailable" });
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(new Response("<html>", { status: 502 })) });
    await expect(listEvents()).rejects.toMatchObject({ code: "unavailable" });
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(new Response("", { status: 401 })) });
    await expect(listEvents()).rejects.toMatchObject({ code: "unauthorized" });
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(new Response("", { status: 403 })) });
    await expect(listEvents()).rejects.toMatchObject({ code: "forbidden" });
  });

  it("network failure is unavailable and an invalid list body too", async () => {
    configureAdmin({ fetchFn: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) });
    const err = await listEvents().catch((e) => e);
    expect(err).toBeInstanceOf(AdminApiError);
    expect(err.code).toBe("unavailable");
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(j({ not: "array" })) });
    await expect(listEvents()).rejects.toMatchObject({ code: "unavailable" });
  });
});

describe("guestOrigin", () => {
  it("uses NEXT_PUBLIC_GUEST_ORIGIN, trimming trailing slashes", () => {
    vi.stubEnv("NEXT_PUBLIC_GUEST_ORIGIN", "https://guest.example.dev//");
    expect(guestOrigin()).toBe("https://guest.example.dev");
    vi.stubEnv("NEXT_PUBLIC_GUEST_ORIGIN", "http://localhost:3000");
    expect(guestOrigin()).toBe("http://localhost:3000");
  });
  it("falls back to the window origin when unset", () => {
    vi.stubEnv("NEXT_PUBLIC_GUEST_ORIGIN", "");
    expect(guestOrigin()).toBe(window.location.origin);
  });
  it.each(["http://evil.example", "javascript:alert(1)", "https://", "ftp://x.test", "http://localhost.evil.com", "not a url"])(
    "ignores invalid value %s",
    (v) => {
      vi.stubEnv("NEXT_PUBLIC_GUEST_ORIGIN", v);
      expect(guestOrigin()).toBe(window.location.origin);
    },
  );
});

describe("static export hygiene", () => {
  const out = path.resolve(import.meta.dirname, "..", "out");
  it.skipIf(!existsSync(out))("web/out has no admin secret, secret header or Drive API key", () => {
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const full = path.join(dir, name);
        if (statSync(full).isDirectory()) walk(full);
        else {
          const text = readFileSync(full).toString("latin1");
          if (/x-admin-secret|ADMIN_SECRET|AIza[0-9A-Za-z_-]{20}/i.test(text)) hits.push(full);
        }
      }
    };
    walk(out);
    expect(hits).toEqual([]);
  });
});

describe("adminApi expired Access session", () => {
  it("maps an opaque redirect to forbidden", async () => {
    const opaque = { type: "opaqueredirect", status: 0, ok: false } as unknown as Response;
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(opaque) });
    await expect(listEvents()).rejects.toMatchObject({ code: "forbidden" });
  });

  it("maps a status 0 response to forbidden", async () => {
    const zero = { type: "basic", status: 0, ok: false } as unknown as Response;
    configureAdmin({ fetchFn: vi.fn().mockResolvedValue(zero) });
    await expect(syncEvent("a")).rejects.toMatchObject({ code: "forbidden" });
  });

  it("keeps unavailable for an ordinary network failure", async () => {
    configureAdmin({ fetchFn: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) });
    await expect(listEvents()).rejects.toMatchObject({ code: "unavailable" });
  });
});

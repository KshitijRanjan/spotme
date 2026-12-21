import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, configure, findMe, getEvent, warmUp } from "@/lib/api";

function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

const blob = new Blob(["x"], { type: "image/jpeg" });
let sleep: ReturnType<typeof vi.fn<(ms: number) => Promise<void>>>;

beforeEach(() => {
  sleep = vi.fn<(ms: number) => Promise<void>>().mockResolvedValue(undefined);
  configure({ baseUrl: "http://api.test", sleep });
});
afterEach(() => {
  configure({ fetchFn: undefined, sleep: undefined, baseUrl: undefined });
  vi.useRealTimers();
});

async function errCode(p: Promise<unknown>) {
  try {
    await p;
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    return (e as ApiError).code;
  }
  throw new Error("did not throw");
}

describe("findMe", () => {
  it("returns photos on 200 and posts multipart field file", async () => {
    const photos = [{ id: "1", url: "u", thumb_url: "t" }];
    const f = vi.fn().mockResolvedValue(json(200, { photos }));
    configure({ fetchFn: f });
    expect(await findMe("wed", blob)).toEqual(photos);
    const [url, init] = f.mock.calls[0];
    expect(url).toBe("http://api.test/events/wed/find-me");
    expect(init.method).toBe("POST");
    expect((init.body as FormData).get("file")).toBeInstanceOf(Blob);
  });

  it("findMe retries once after 503 with Retry-After", async () => {
    const photos = [{ id: "1", url: "u", thumb_url: "t" }];
    const f = vi
      .fn()
      .mockResolvedValueOnce(json(503, { error: "unavailable" }, { "Retry-After": "3" }))
      .mockResolvedValueOnce(json(200, { photos }));
    configure({ fetchFn: f });
    expect(await findMe("wed", blob)).toEqual(photos);
    expect(f).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenCalledWith(3000);
  });

  it("caps Retry-After at 10s and defaults to 5s", async () => {
    const f = vi
      .fn()
      .mockResolvedValueOnce(json(503, {}, { "Retry-After": "120" }))
      .mockResolvedValueOnce(json(200, { photos: [] }))
      .mockResolvedValue(json(503, {}));
    configure({ fetchFn: f });
    await findMe("wed", blob);
    expect(sleep).toHaveBeenLastCalledWith(10000);
    await errCode(findMe("wed", blob));
    expect(sleep).toHaveBeenLastCalledWith(5000);
  });

  it("second 503 becomes unavailable with no third attempt", async () => {
    const f = vi.fn().mockResolvedValue(json(503, {}, { "Retry-After": "1" }));
    configure({ fetchFn: f });
    expect(await errCode(findMe("wed", blob))).toBe("unavailable");
    expect(f).toHaveBeenCalledTimes(2);
  });

  it("findMe maps 422 no_face to ApiError(no_face)", async () => {
    configure({ fetchFn: vi.fn().mockResolvedValue(json(422, { error: "no_face" })) });
    expect(await errCode(findMe("wed", blob))).toBe("no_face");
  });

  it("maps 429 to rate_limited", async () => {
    configure({ fetchFn: vi.fn().mockResolvedValue(json(429, { error: "rate_limited" })) });
    expect(await errCode(findMe("wed", blob))).toBe("rate_limited");
  });

  it.each(["bad_type", "too_large", "corrupt"])("maps 400 %s", async (code) => {
    configure({ fetchFn: vi.fn().mockResolvedValue(json(400, { error: code })) });
    expect(await errCode(findMe("wed", blob))).toBe(code);
  });

  it("maps 500 internal, unknown bodies and 404 to unavailable", async () => {
    for (const r of [
      json(500, { error: "internal" }),
      json(502, "<html>"),
      json(404, { error: "not_found" }),
      json(400, { error: "weird" }),
    ]) {
      configure({ fetchFn: vi.fn().mockResolvedValue(r) });
      expect(await errCode(findMe("wed", blob))).toBe("unavailable");
    }
  });

  it("maps network failure to unavailable", async () => {
    configure({ fetchFn: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) });
    expect(await errCode(findMe("wed", blob))).toBe("unavailable");
  });

  it("maps a 60s timeout to unavailable", async () => {
    vi.useFakeTimers();
    const f = vi.fn(
      (_u: string, init?: RequestInit) =>
        new Promise<Response>((_res, rej) => {
          init!.signal!.addEventListener("abort", () =>
            rej(new DOMException("aborted", "AbortError")),
          );
        }),
    );
    configure({ fetchFn: f });
    const p = errCode(findMe("wed", blob));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(await p).toBe("unavailable");
  });
});

describe("getEvent", () => {
  it("returns the event, or null on 404", async () => {
    configure({ fetchFn: vi.fn().mockResolvedValue(json(200, { slug: "a", name: "A" })) });
    expect(await getEvent("a")).toEqual({ slug: "a", name: "A", expiresAt: null });
    configure({ fetchFn: vi.fn().mockResolvedValue(json(404, { error: "not_found" })) });
    expect(await getEvent("zz")).toBeNull();
  });

  it("retries once after 503 then resolves, calling onWaking", async () => {
    const f = vi
      .fn()
      .mockResolvedValueOnce(json(503, {}, { "Retry-After": "2" }))
      .mockResolvedValueOnce(json(200, { slug: "a", name: "A" }));
    configure({ fetchFn: f });
    const onWaking = vi.fn();
    expect(await getEvent("a", { onWaking })).toEqual({ slug: "a", name: "A", expiresAt: null });
    expect(f).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenCalledWith(2000);
    expect(onWaking).toHaveBeenCalledTimes(1);
  });

  it("503 then 503 is unavailable with no third attempt", async () => {
    const f = vi.fn().mockResolvedValue(json(503, {}));
    configure({ fetchFn: f });
    expect(await errCode(getEvent("a"))).toBe("unavailable");
    expect(f).toHaveBeenCalledTimes(2);
  });

  it("throws unavailable on server/network failure", async () => {
    configure({ fetchFn: vi.fn().mockResolvedValue(json(500, { error: "internal" })) });
    expect(await errCode(getEvent("a"))).toBe("unavailable");
    configure({ fetchFn: vi.fn().mockRejectedValue(new TypeError("x")) });
    expect(await errCode(getEvent("a"))).toBe("unavailable");
  });
});

describe("warmUp", () => {
  it("warmUp swallows network errors", async () => {
    configure({ fetchFn: vi.fn().mockRejectedValue(new TypeError("offline")) });
    await expect(warmUp()).resolves.toBeUndefined();
  });
  it("swallows 503s", async () => {
    configure({ fetchFn: vi.fn().mockResolvedValue(json(503, {})) });
    await expect(warmUp()).resolves.toBeUndefined();
  });
});

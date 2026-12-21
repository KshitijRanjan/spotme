import { unzipSync } from "fflate";
import { describe, expect, it, vi } from "vitest";
import type { Photo } from "@/lib/api";
import { buildZip, extFromUrl } from "@/lib/zip";

const mk = (n: number, url = (i: number) => `https://cdn.test/o/p${i}.jpg`): Photo[] =>
  Array.from({ length: n }, (_, i) => ({ id: `p${i + 1}`, url: url(i + 1), thumb_url: `/t${i + 1}.jpg` }));

const body = (u: string) => new Response(new TextEncoder().encode(`data:${u}`), { status: 200 });
const okFetch = (async (u: RequestInfo | URL) => body(String(u))) as typeof fetch;

function blobBytes(blob: Blob): Promise<Uint8Array> {
  // jsdom's Blob has no arrayBuffer(); read it with FileReader.
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(new Uint8Array(r.result as ArrayBuffer));
    r.onerror = () => reject(r.error);
    r.readAsArrayBuffer(blob);
  });
}

async function unzip(blob: Blob) {
  return unzipSync(await blobBytes(blob));
}

describe("buildZip", () => {
  it("buildZip reports progress once per photo", async () => {
    const calls: [number, number][] = [];
    await buildZip(mk(7), (d, t) => calls.push([d, t]), okFetch);
    expect(calls).toHaveLength(7);
    expect(calls.map((c) => c[0])).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(calls.every((c) => c[1] === 7)).toBe(true);
  });

  it("buildZip continues when one fetch fails and reports failed=1", async () => {
    const f = (async (u: RequestInfo | URL) => {
      if (String(u).includes("p2.")) throw new TypeError("network");
      return body(String(u));
    }) as typeof fetch;
    const onProgress = vi.fn();
    const { blob, failed } = await buildZip(mk(3), onProgress, f);
    expect(failed).toBe(1);
    expect(onProgress).toHaveBeenCalledTimes(3);
    expect(onProgress).toHaveBeenLastCalledWith(3, 3);
    expect(Object.keys(await unzip(blob))).toHaveLength(2);
  });

  it("zip contains one entry per successful photo with unique names", async () => {
    const photos = mk(5);
    const { blob, failed } = await buildZip(photos, () => {}, okFetch);
    expect(failed).toBe(0);
    const files = await unzip(blob);
    const names = Object.keys(files);
    expect(names).toEqual(["001-p1.jpg", "002-p2.jpg", "003-p3.jpg", "004-p4.jpg", "005-p5.jpg"]);
    expect(new Set(names).size).toBe(5);
    expect(new TextDecoder().decode(files["003-p3.jpg"])).toBe("data:https://cdn.test/o/p3.jpg");
  });

  it("counts non-2xx responses as failed", async () => {
    const f = (async (u: RequestInfo | URL) =>
      String(u).includes("p1.") ? new Response("nope", { status: 404 }) : body(String(u))) as typeof fetch;
    const { failed, blob } = await buildZip(mk(2), () => {}, f);
    expect(failed).toBe(1);
    expect(Object.keys(await unzip(blob))).toEqual(["002-p2.jpg"]);
  });

  it("rejects with a clear error when every fetch fails", async () => {
    const f = (async () => new Response("x", { status: 500 })) as typeof fetch;
    const onProgress = vi.fn();
    await expect(buildZip(mk(3), onProgress, f)).rejects.toThrow(/none of the photos/i);
    expect(onProgress).toHaveBeenLastCalledWith(3, 3);
  });

  it("derives extensions from the url path", async () => {
    expect(extFromUrl("https://x/a/B.JPG")).toBe("jpg");
    expect(extFromUrl("https://x/a/b.heic")).toBe("heic");
    expect(extFromUrl("https://x/a/b")).toBe("jpg");
    expect(extFromUrl("https://x/a/b.png?sig=abc.def#frag")).toBe("png");
    expect(extFromUrl("https://x/a.b/c")).toBe("jpg");
    expect(extFromUrl("https://x/a/b.weird-ext!")).toBe("jpg");
    const { blob } = await buildZip(mk(2, (i) => (i === 1 ? "https://x/a/P.HEIC?x=1" : "https://x/a/q")), () => {}, okFetch);
    expect(Object.keys(await unzip(blob))).toEqual(["001-p1.heic", "002-p2.jpg"]);
  });

  it("keeps input order when fetches complete out of order", async () => {
    const f = (async (u: RequestInfo | URL) => {
      const delay = String(u).includes("p1.") ? 30 : 1;
      await new Promise((r) => setTimeout(r, delay));
      return body(String(u));
    }) as typeof fetch;
    const { blob } = await buildZip(mk(4), () => {}, f);
    expect(Object.keys(await unzip(blob))).toEqual(["001-p1.jpg", "002-p2.jpg", "003-p3.jpg", "004-p4.jpg"]);
  });

  it("respects the concurrency limit (default 3)", async () => {
    let inFlight = 0;
    let max = 0;
    const f = (async (u: RequestInfo | URL) => {
      inFlight++;
      max = Math.max(max, inFlight);
      await new Promise((r) => setTimeout(r, 5));
      inFlight--;
      return body(String(u));
    }) as typeof fetch;
    await buildZip(mk(10), () => {}, f);
    expect(max).toBe(3);
    max = 0;
    await buildZip(mk(10), () => {}, f, { concurrency: 2 });
    expect(max).toBe(2);
  });

  it("uses cors mode without credentials", async () => {
    const f = vi.fn(okFetch as (...a: Parameters<typeof fetch>) => Promise<Response>);
    await buildZip(mk(1), () => {}, f as unknown as typeof fetch);
    expect(f.mock.calls[0][1]).toMatchObject({ mode: "cors", credentials: "omit" });
  });

  it("aborts mid-way and stops fetching", async () => {
    const ctrl = new AbortController();
    let calls = 0;
    const f = (async (u: RequestInfo | URL) => {
      if (++calls >= 3) ctrl.abort();
      return body(String(u));
    }) as typeof fetch;
    await expect(buildZip(mk(30), () => {}, f, { signal: ctrl.signal })).rejects.toMatchObject({ name: "AbortError" });
    expect(calls).toBeLessThan(10);
  });
});

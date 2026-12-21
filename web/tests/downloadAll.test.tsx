import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Photo } from "@/lib/api";

const buildZip = vi.fn();
vi.mock("@/lib/zip", async (orig) => ({ ...(await orig<typeof import("@/lib/zip")>()), buildZip: (...a: unknown[]) => buildZip(...a) }));

import DownloadAll, { MAX_PHOTOS_PER_ZIP, REVOKE_AFTER_MS } from "@/components/DownloadAll";
import { ZipAllFailedError } from "@/lib/zip";

const mk = (n: number): Photo[] =>
  Array.from({ length: n }, (_, i) => ({ id: `p${i + 1}`, url: `/o${i + 1}.jpg`, thumb_url: `/t${i + 1}.jpg` }));

let clicked: { download: string; href: string }[] = [];
const created: string[] = [];
const revoked: string[] = [];
const timeouts: { fn: () => void; ms: number }[] = [];

beforeEach(() => {
  vi.clearAllMocks();
  clicked = [];
  created.length = 0;
  revoked.length = 0;
  timeouts.length = 0;
  let n = 0;
  URL.createObjectURL = vi.fn(() => {
    const u = `blob:test/${++n}`;
    created.push(u);
    return u;
  });
  URL.revokeObjectURL = vi.fn((u: string) => void revoked.push(u));
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push({ download: this.download, href: this.href });
  });
});
afterEach(() => vi.restoreAllMocks());

const ok = (failed = 0) => async (ps: Photo[], onProgress: (d: number, t: number) => void) => {
  ps.forEach((_, i) => onProgress(i + 1, ps.length));
  return { blob: new Blob(["zip"]), failed };
};

describe("DownloadAll", () => {
  it("exports the batch limit", () => expect(MAX_PHOTOS_PER_ZIP).toBe(100));

  it("downloads spotme-photos.zip for a small set and confirms", async () => {
    const real = globalThis.setTimeout;
    vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: () => void, ms?: number, ...a: unknown[]) => {
      if (ms === REVOKE_AFTER_MS) {
        timeouts.push({ fn, ms });
        return 0 as unknown as ReturnType<typeof setTimeout>; // captured, run by hand below
      }
      return real(fn, ms, ...a);
    }) as typeof setTimeout);
    buildZip.mockImplementation(ok());
    render(<DownloadAll photos={mk(5)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (5)" }));
    expect(clicked).toEqual([{ download: "spotme-photos.zip", href: "blob:test/1" }]);
    expect(await screen.findByText(/Downloaded/)).toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Download all (5)" })).toBeEnabled();
    expect(REVOKE_AFTER_MS).toBe(30_000);
    expect(revoked).not.toContain("blob:test/1");
    const revoke = timeouts.find((t) => t.ms === REVOKE_AFTER_MS);
    expect(revoke).toBeDefined();
    revoke!.fn();
    expect(revoked).toContain("blob:test/1");
  });

  it("shows one disabled button, progress bar and Cancel while building, with no duplicates", async () => {
    let report!: (d: number, t: number) => void;
    let finish!: (v: { blob: Blob; failed: number }) => void;
    buildZip.mockImplementation((_p: Photo[], onProgress: typeof report) => {
      report = onProgress;
      return new Promise((r) => (finish = r));
    });
    render(<DownloadAll photos={mk(40)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (40)" }));
    act(() => report(12, 40));
    const bar = screen.getByRole("progressbar");
    expect(bar).toHaveAttribute("aria-valuenow", "12");
    expect(bar).toHaveAttribute("aria-valuemax", "40");
    expect(screen.getByText("Preparing 12 of 40…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Download all/ })).toBeDisabled();
    expect(screen.getAllByRole("button", { name: /Download all/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    await act(async () => finish({ blob: new Blob(["z"]), failed: 0 }));
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("ignores a double click (one build)", async () => {
    buildZip.mockImplementation(() => new Promise(() => {}));
    render(<DownloadAll photos={mk(3)} />);
    const b = screen.getByRole("button", { name: "Download all (3)" });
    await act(async () => {
      b.click();
      b.click();
    });
    expect(buildZip).toHaveBeenCalledTimes(1);
  });

  it("reports photos that could not be downloaded", async () => {
    buildZip.mockImplementation(ok(2));
    render(<DownloadAll photos={mk(5)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (5)" }));
    expect(await screen.findByText(/2 photos couldn.t be downloaded/)).toBeInTheDocument();
  });

  it("shows a friendly error with Retry when everything fails", async () => {
    buildZip.mockRejectedValueOnce(new ZipAllFailedError());
    render(<DownloadAll photos={mk(5)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (5)" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn.t download/i);
    expect(clicked).toHaveLength(0);
    buildZip.mockImplementation(ok());
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(clicked).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("cancel aborts the build and returns to idle", async () => {
    let signal!: AbortSignal;
    buildZip.mockImplementation(
      (_p: Photo[], _o: unknown, _f: unknown, opts: { signal: AbortSignal }) =>
        new Promise((_, rej) => {
          signal = opts.signal;
          signal.addEventListener("abort", () => rej(new DOMException("x", "AbortError")));
        }),
    );
    render(<DownloadAll photos={mk(3)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (3)" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(signal.aborted).toBe(true);
    expect(await screen.findByRole("button", { name: "Download all (3)" })).toBeEnabled();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("aborts the build on unmount", async () => {
    let signal!: AbortSignal;
    buildZip.mockImplementation((_p: Photo[], _o: unknown, _f: unknown, opts: { signal: AbortSignal }) => {
      signal = opts.signal;
      return new Promise(() => {});
    });
    const { unmount } = render(<DownloadAll photos={mk(3)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (3)" }));
    unmount();
    expect(signal.aborted).toBe(true);
  });

  it("splits more than 100 photos into parts, one click per part", async () => {
    buildZip.mockImplementation(ok());
    render(<DownloadAll photos={mk(250)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (250) in 3 parts" }));
    expect(buildZip.mock.calls[0][0]).toHaveLength(100);
    expect(clicked[0].download).toBe("spotme-photos-part-1-of-3.zip");
    await userEvent.click(await screen.findByRole("button", { name: "Download part 2 of 3" }));
    expect(buildZip.mock.calls[1][0].map((p: Photo) => p.id)[0]).toBe("p101");
    expect(clicked[1].download).toBe("spotme-photos-part-2-of-3.zip");
    await userEvent.click(await screen.findByRole("button", { name: "Download part 3 of 3" }));
    expect(buildZip.mock.calls[2][0]).toHaveLength(50);
    expect(clicked[2].download).toBe("spotme-photos-part-3-of-3.zip");
    expect(await screen.findByRole("button", { name: "Download all (250) in 3 parts" })).toBeEnabled();
  });

  it("uses a single file at exactly 100 photos", async () => {
    buildZip.mockImplementation(ok());
    render(<DownloadAll photos={mk(100)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (100)" }));
    expect(clicked[0].download).toBe("spotme-photos.zip");
  });

  it("revokes outstanding object URLs on unmount", async () => {
    buildZip.mockImplementation(ok());
    const { unmount } = render(<DownloadAll photos={mk(2)} />);
    await userEvent.click(screen.getByRole("button", { name: "Download all (2)" }));
    unmount();
    expect(revoked).toContain("blob:test/1");
  });
});

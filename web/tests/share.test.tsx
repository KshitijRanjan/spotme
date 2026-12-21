import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (orig) => {
  const actual = await orig<typeof import("@/lib/api")>();
  return { ...actual, getEvent: vi.fn(), warmUp: vi.fn().mockResolvedValue(undefined), findMe: vi.fn() };
});
vi.mock("@/components/Camera", () => ({
  default: ({ onCapture }: { onCapture: (b: Blob) => void }) => (
    <button type="button" onClick={() => onCapture(new Blob(["x"]))}>
      shoot
    </button>
  ),
}));
vi.mock("@/lib/qr", async (orig) => {
  const actual = await orig<typeof import("@/lib/qr")>();
  return { ...actual, qrPngBlob: vi.fn().mockResolvedValue(new Blob(["png"], { type: "image/png" })) };
});

import * as api from "@/lib/api";
import * as qr from "@/lib/qr";
import EventView from "@/components/EventView";
import ShareDialog from "@/components/ShareDialog";

const URL_ = "http://localhost:3000/e/asha-raj";

beforeEach(() => {
  vi.clearAllMocks();
  document.body.style.overflow = "";
  vi.mocked(api.getEvent).mockResolvedValue({ slug: "asha-raj", name: "Asha & Raj" });
});
afterEach(() => {
  vi.useRealTimers();
  Reflect.deleteProperty(navigator, "share");
});

describe("qr helpers", () => {
  it("qrSvg returns an svg for the event url", async () => {
    const svg = await qr.qrSvg(URL_);
    expect(svg.trimStart().startsWith("<svg")).toBe(true);
    expect(svg).toContain("#1f1e1d");
  });

  it("eventUrl encodes the slug and uses the given origin", () => {
    expect(qr.eventUrl("a b/c", "https://x.test")).toBe("https://x.test/e/a%20b%2Fc");
    expect(qr.eventUrl("s")).toBe(`${window.location.origin}/e/s`);
  });

  it("qrPngBlob draws the svg on a white canvas and returns a png blob", async () => {
    const actual = await vi.importActual<typeof import("@/lib/qr")>("@/lib/qr");
    const calls: string[] = [];
    const ctx = { fillRect: () => calls.push("fillRect"), drawImage: () => calls.push("drawImage"), set fillStyle(v: string) { calls.push(`fill:${v}`); } };
    const canvas = {
      width: 0,
      height: 0,
      getContext: () => ctx,
      toBlob: (cb: (b: Blob | null) => void) => cb(new Blob(["p"], { type: "image/png" })),
    };
    const realCreate = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation((t: string) => (t === "canvas" ? (canvas as unknown as HTMLElement) : realCreate(t)));
    class FakeImage {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_v: string) {
        queueMicrotask(() => this.onload?.());
      }
    }
    vi.stubGlobal("Image", FakeImage);
    URL.createObjectURL = vi.fn(() => "blob:svg");
    URL.revokeObjectURL = vi.fn();
    const blob = await actual.qrPngBlob("<svg xmlns='http://www.w3.org/2000/svg'/>", 512);
    expect(blob.type).toBe("image/png");
    expect(canvas.width).toBe(512);
    expect(calls).toEqual(["fill:#ffffff", "fillRect", "drawImage"]);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:svg");
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });
});

describe("ShareDialog", () => {
  it("renders the QR as inline svg with an accessible label, link and copy button", async () => {
    render(<ShareDialog url={URL_} name="Asha & Raj" onClose={() => {}} />);
    const dlg = await screen.findByRole("dialog", { name: "Share this event" });
    expect(within(dlg).getByText("Scan to find your photos")).toBeInTheDocument();
    const img = await within(dlg).findByRole("img", { name: "QR code for Asha & Raj" });
    expect(img.innerHTML.startsWith("<svg")).toBe(true);
    expect(within(dlg).getByRole("button", { name: "Copy link" })).toBeInTheDocument();
    expect(within(dlg).queryByRole("button", { name: /^Share/ })).not.toBeInTheDocument(); // no navigator.share
  });

  it("copy link writes the event url to the clipboard and announces \"Link copied\"", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    render(<ShareDialog url={URL_} name="Asha & Raj" onClose={() => {}} />);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await user.click(screen.getByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(URL_);
    expect(await screen.findByText("Link copied")).toBeInTheDocument();
  });

  it("Share uses navigator.share when available", async () => {
    const user = userEvent.setup();
    const share = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { value: share, configurable: true });
    render(<ShareDialog url={URL_} name="Asha & Raj" onClose={() => {}} />);
    await user.click(screen.getByRole("button", { name: "Share…" }));
    expect(share).toHaveBeenCalledWith({ title: "Asha & Raj", text: "Find your photos from Asha & Raj", url: URL_ });
  });

  it("Download PNG produces a download named <slug>-qr.png", async () => {
    const user = userEvent.setup();
    URL.createObjectURL = vi.fn(() => "blob:png");
    URL.revokeObjectURL = vi.fn();
    const names: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      names.push(this.download);
    });
    render(<ShareDialog url={URL_} name="Asha & Raj" onClose={() => {}} />);
    await user.click(screen.getByRole("button", { name: "Download QR" }));
    await vi.waitFor(() => expect(names).toEqual(["asha-raj-qr.png"]));
    expect(qr.qrPngBlob).toHaveBeenCalled();
    click.mockRestore();
  });
});

async function openFromEvent() {
  const user = userEvent.setup();
  render(<EventView slug="asha-raj" />);
  await screen.findByRole("heading", { name: "Asha & Raj" });
  return user;
}

describe("Share button in EventView", () => {
  it("share button opens dialog with QR, link and copy button", async () => {
    const user = await openFromEvent();
    await user.click(screen.getByRole("button", { name: "Share this event" }));
    const dlg = await screen.findByRole("dialog");
    expect(await within(dlg).findByRole("img", { name: "QR code for Asha & Raj" })).toBeInTheDocument();
    expect(within(dlg).getByRole("button", { name: "Copy link" })).toBeInTheDocument();
    expect(within(dlg).getByText(`${window.location.origin}/e/asha-raj`)).toBeInTheDocument();
  });

  it("Esc closes dialog and focus returns to Share button", async () => {
    const user = await openFromEvent();
    const btn = screen.getByRole("button", { name: "Share this event" });
    await user.click(btn);
    await screen.findByRole("dialog");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(btn).toHaveFocus();
    expect(document.body.style.overflow).toBe("");
  });

  it("share button is present in idle, results and error states", async () => {
    const user = await openFromEvent();
    expect(screen.getByRole("button", { name: "Share this event" })).toBeInTheDocument();

    vi.mocked(api.findMe).mockResolvedValueOnce([{ id: "p1", url: "/o.jpg", thumb_url: "/t.jpg" }]);
    await user.click(screen.getByRole("button", { name: "Find my photos" }));
    await user.click(screen.getByRole("button", { name: "shoot" }));
    await screen.findByRole("heading", { name: /1 photo found/i });
    expect(screen.getByRole("button", { name: "Share this event" })).toBeInTheDocument();

    vi.mocked(api.findMe).mockRejectedValueOnce(new api.ApiError("unavailable"));
    await user.click(screen.getByRole("button", { name: "Try another selfie" }));
    await user.click(screen.getByRole("button", { name: "shoot" }));
    await screen.findByRole("heading", { name: /having trouble connecting/i });
    expect(screen.getByRole("button", { name: "Share this event" })).toBeInTheDocument();
  });

  it("share button is absent while scanning and in the camera", async () => {
    const user = await openFromEvent();
    await user.click(screen.getByRole("button", { name: "Find my photos" }));
    expect(screen.queryByRole("button", { name: "Share this event" })).not.toBeInTheDocument();
    vi.mocked(api.findMe).mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "shoot" }));
    await act(async () => {});
    expect(screen.getByText(/scanning the gallery/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Share this event" })).not.toBeInTheDocument();
  });
});

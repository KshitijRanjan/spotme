import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (orig) => {
  const actual = await orig<typeof import("@/lib/api")>();
  return { ...actual, getEvent: vi.fn(), warmUp: vi.fn().mockResolvedValue(undefined), findMe: vi.fn() };
});
vi.mock("@/components/Camera", () => ({
  default: ({ onCapture }: { onCapture: (b: Blob) => void }) => (
    <button type="button" onClick={() => onCapture(new Blob(["selfie"], { type: "image/jpeg" }))}>
      shutter
    </button>
  ),
}));

import * as api from "@/lib/api";
import type { ApiErrorCode, Photo } from "@/lib/api";
import { paginate } from "@/lib/paginate";
import ResultsGrid from "@/components/ResultsGrid";
import { ERROR_STATES } from "@/components/states";
import EventView from "@/components/EventView";

const mk = (n: number): Photo[] =>
  Array.from({ length: n }, (_, i) => ({ id: `p${i + 1}`, url: `/o${i + 1}.jpg`, thumb_url: `/t${i + 1}.jpg` }));

beforeEach(() => {
  vi.clearAllMocks();
  window.HTMLElement.prototype.scrollIntoView = vi.fn();
});

describe("paginate", () => {
  it("paginate returns 24 per page and correct page count for 50 items (3 pages)", () => {
    const items = Array.from({ length: 50 }, (_, i) => i);
    expect(paginate(items, 1)).toEqual({ items: items.slice(0, 24), pages: 3 });
    expect(paginate(items, 2).items).toHaveLength(24);
    expect(paginate(items, 3).items).toHaveLength(2);
  });
  it("paginate clamps out-of-range page", () => {
    const items = Array.from({ length: 50 }, (_, i) => i);
    expect(paginate(items, 99).items).toEqual(items.slice(48));
    expect(paginate(items, 0).items).toEqual(items.slice(0, 24));
    expect(paginate(items, -4).items[0]).toBe(0);
  });
  it("paginate handles an empty list", () => {
    expect(paginate([], 1)).toEqual({ items: [], pages: 1 });
  });
});

describe("ResultsGrid", () => {
  it("ResultsGrid shows empty-state message for zero photos", () => {
    const onRetake = vi.fn();
    render(<ResultsGrid photos={[]} onRetake={onRetake} />);
    expect(screen.getByText(/no photos found yet/i)).toBeInTheDocument();
    expect(screen.getByText(/new photos may still be uploading/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retake|another selfie/i }));
    expect(onRetake).toHaveBeenCalled();
  });

  it("shows singular and plural counts", () => {
    const { rerender } = render(<ResultsGrid photos={mk(1)} onRetake={() => {}} />);
    expect(screen.getByText("1 photo found")).toBeInTheDocument();
    rerender(<ResultsGrid photos={mk(3)} onRetake={() => {}} />);
    expect(screen.getByText("3 photos found")).toBeInTheDocument();
  });

  it("renders lazy thumbnails with alt text and no pager for a single page", () => {
    render(<ResultsGrid photos={mk(3)} onRetake={() => {}} />);
    const img = screen.getByAltText("Photo 2 of 3");
    expect(img).toHaveAttribute("src", "/t2.jpg");
    expect(img).toHaveAttribute("loading", "lazy");
    expect(img).toHaveAttribute("decoding", "async");
    expect(screen.queryByRole("button", { name: /next/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/page \d+ of/i)).not.toBeInTheDocument();
  });

  it("pages through results; Prev/Next disabled at the ends; shows right photos", async () => {
    const user = userEvent.setup();
    render(<ResultsGrid photos={mk(50)} onRetake={() => {}} />);
    expect(screen.getByText("Page 1 of 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /previous/i })).toBeDisabled();
    expect(screen.getAllByRole("img")).toHaveLength(24);
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(screen.getByText("Page 2 of 3")).toBeInTheDocument();
    expect(screen.getByAltText("Photo 25 of 50")).toHaveAttribute("src", "/t25.jpg");
    expect(screen.queryByAltText("Photo 1 of 50")).not.toBeInTheDocument();
    expect(window.HTMLElement.prototype.scrollIntoView).toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(screen.getAllByRole("img")).toHaveLength(2);
    expect(screen.getByRole("button", { name: /next/i })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: /previous/i }));
    expect(screen.getByText("Page 2 of 3")).toBeInTheDocument();
  });

  it("renders the actions slot in the header", () => {
    render(<ResultsGrid photos={mk(2)} onRetake={() => {}} actions={<button type="button">Download all</button>} />);
    expect(screen.getByRole("button", { name: "Download all" })).toBeInTheDocument();
  });

  it("shows a placeholder tile when a thumbnail fails", () => {
    render(<ResultsGrid photos={mk(2)} onRetake={() => {}} />);
    fireEvent.error(screen.getByAltText("Photo 1 of 2"));
    expect(screen.queryByAltText("Photo 1 of 2")).not.toBeInTheDocument();
    expect(screen.getByTestId("thumb-placeholder-p1")).toBeInTheDocument();
    expect(screen.getByAltText("Photo 2 of 2")).toBeInTheDocument();
  });

  it("opens a lightbox, navigates across the whole set, closes with Esc", async () => {
    const user = userEvent.setup();
    render(<ResultsGrid photos={mk(30)} onRetake={() => {}} />);
    const opener = screen.getByRole("button", { name: /open photo 1 of 30/i });
    await user.click(opener);
    const dlg = screen.getByRole("dialog");
    expect(within(dlg).getByRole("img")).toHaveAttribute("src", "/o1.jpg");
    const dl = within(dlg).getByRole("link", { name: /download/i });
    expect(dl).toHaveAttribute("href", "/o1.jpg");
    expect(dl).toHaveAttribute("download");
    expect(dl).toHaveAttribute("target", "_blank");
    expect(dl).toHaveAttribute("rel", "noopener");
    expect(within(dlg).getByRole("button", { name: /previous/i })).toBeDisabled();
    await user.click(within(dlg).getByRole("button", { name: /next/i }));
    expect(within(dlg).getByRole("img")).toHaveAttribute("src", "/o2.jpg");
    await user.keyboard("{ArrowRight}");
    expect(within(dlg).getByRole("img")).toHaveAttribute("src", "/o3.jpg");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("lightbox can go beyond the current page", async () => {
    const user = userEvent.setup();
    render(<ResultsGrid photos={mk(30)} onRetake={() => {}} />);
    await user.click(screen.getByRole("button", { name: /open photo 24 of 30/i }));
    const dlg = screen.getByRole("dialog");
    await user.click(within(dlg).getByRole("button", { name: /next/i }));
    expect(within(dlg).getByRole("img")).toHaveAttribute("src", "/o25.jpg");
  });

  it("lightbox falls back to the thumbnail when the original fails", async () => {
    const user = userEvent.setup();
    render(<ResultsGrid photos={mk(2)} onRetake={() => {}} />);
    await user.click(screen.getByRole("button", { name: /open photo 1 of 2/i }));
    const img = within(screen.getByRole("dialog")).getByRole("img");
    fireEvent.error(img);
    expect(within(screen.getByRole("dialog")).getByRole("img")).toHaveAttribute("src", "/t1.jpg");
  });
});

describe("error states", () => {
  const codes = Object.keys(ERROR_STATES) as ApiErrorCode[];
  it("covers every error code", () => {
    expect(codes.sort()).toEqual(["bad_type", "corrupt", "no_face", "rate_limited", "too_large", "unavailable"]);
  });
  it.each([
    ["no_face", /couldn.t see a face/i, /retake/i],
    ["bad_type", /couldn.t read that photo/i, /retake|another/i],
    ["too_large", /couldn.t read that photo/i, /retake|another/i],
    ["corrupt", /couldn.t read that photo/i, /retake|another/i],
    ["rate_limited", /too many tries/i, /try again/i],
    ["unavailable", /trouble connecting/i, /try again/i],
  ] as const)("%s renders message and action", async (code, msg, action) => {
    vi.mocked(api.getEvent).mockResolvedValue({ slug: "a", name: "Ev", expiresAt: null });
    vi.mocked(api.findMe).mockRejectedValue(new api.ApiError(code));
    render(<EventView slug="a" />);
    fireEvent.click(await screen.findByRole("button", { name: /find my photos/i }));
    fireEvent.click(await screen.findByRole("button", { name: "shutter" }));
    expect(await screen.findByText(msg)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: action })).toBeInTheDocument();
  });
});

describe("EventView flows", () => {
  async function reachResults(photos: Photo[]) {
    vi.mocked(api.getEvent).mockResolvedValue({ slug: "a", name: "Ev", expiresAt: null });
    vi.mocked(api.findMe).mockResolvedValue(photos);
    render(<EventView slug="a" />);
    fireEvent.click(await screen.findByRole("button", { name: /find my photos/i }));
    fireEvent.click(await screen.findByRole("button", { name: "shutter" }));
  }

  it("retake button clears selfie and results", async () => {
    await reachResults(mk(3));
    expect(await screen.findByText("3 photos found")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /another selfie|retake/i }));
    expect(screen.queryByText("3 photos found")).not.toBeInTheDocument();
    expect(screen.queryByAltText("Photo 1 of 3")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "shutter" })).toBeInTheDocument();
  });

  it("zero matches end to end shows empty state and retakes", async () => {
    await reachResults([]);
    expect(await screen.findByText(/no photos found yet/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retake|another selfie/i }));
    expect(screen.getByRole("button", { name: "shutter" })).toBeInTheDocument();
  });

  it("unavailable retry re-sends the same blob without reopening the camera", async () => {
    vi.mocked(api.getEvent).mockResolvedValue({ slug: "a", name: "Ev", expiresAt: null });
    vi.mocked(api.findMe).mockRejectedValueOnce(new api.ApiError("unavailable")).mockResolvedValueOnce(mk(2));
    render(<EventView slug="a" />);
    fireEvent.click(await screen.findByRole("button", { name: /find my photos/i }));
    fireEvent.click(await screen.findByRole("button", { name: "shutter" }));
    fireEvent.click(await screen.findByRole("button", { name: /try again/i }));
    expect(await screen.findByText("2 photos found")).toBeInTheDocument();
    const calls = vi.mocked(api.findMe).mock.calls;
    expect(calls).toHaveLength(2);
    expect(calls[1][1]).toBe(calls[0][1]);
    expect(screen.queryByRole("button", { name: "shutter" })).not.toBeInTheDocument();
  });

  it("Try again from the down state resets to a loading state", async () => {
    vi.mocked(api.getEvent).mockRejectedValueOnce(new api.ApiError("unavailable")).mockReturnValueOnce(new Promise(() => {}));
    render(<EventView slug="a" />);
    fireEvent.click(await screen.findByRole("button", { name: /try again/i }));
    expect(screen.queryByText(/having trouble connecting/i)).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/loading/i);
  });
});

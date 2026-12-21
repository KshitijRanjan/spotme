import { render, screen } from "@testing-library/react";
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

import * as api from "@/lib/api";
import EventView from "@/components/EventView";
import EventEnded from "@/components/EventEnded";

const HEADING = "This event has ended";
const BODY = "The photos were removed to protect everyone's privacy. If you need them, please contact the host.";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

async function errCode(p: Promise<unknown>) {
  try {
    await p;
  } catch (e) {
    expect(e).toBeInstanceOf(api.ApiError);
    return (e as api.ApiError).code;
  }
  throw new Error("did not throw");
}

describe("api", () => {
  // the real implementations (the mock above only replaces them for components)
  let real: typeof import("@/lib/api");
  beforeEach(async () => {
    real = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    real.configure({ baseUrl: "http://api.test", sleep: () => Promise.resolve() });
  });
  afterEach(() => real.configure({ fetchFn: undefined, sleep: undefined, baseUrl: undefined }));

  it("getEvent maps 410 to expired", async () => {
    real.configure({ fetchFn: vi.fn().mockResolvedValue(json(410, { error: "expired" })) });
    expect(await errCode(real.getEvent("old"))).toBe("expired");
    // 404 path unchanged
    real.configure({ fetchFn: vi.fn().mockResolvedValue(json(404, { error: "not_found" })) });
    expect(await real.getEvent("nope")).toBeNull();
  });

  it("getEvent returns expiresAt", async () => {
    const at = "2027-01-20T12:00:00Z";
    real.configure({ fetchFn: vi.fn().mockResolvedValue(json(200, { slug: "a", name: "A", expires_at: at })) });
    expect(await real.getEvent("a")).toEqual({ slug: "a", name: "A", expiresAt: at });
    real.configure({ fetchFn: vi.fn().mockResolvedValue(json(200, { slug: "a", name: "A" })) });
    expect(await real.getEvent("a")).toEqual({ slug: "a", name: "A", expiresAt: null });
  });

  it("findMe maps 410 to expired", async () => {
    real.configure({ fetchFn: vi.fn().mockResolvedValue(json(410, { error: "expired" })) });
    expect(await errCode(real.findMe("old", new Blob(["x"])))).toBe("expired");
  });
});

describe("EventEnded", () => {
  beforeEach(() => vi.clearAllMocks());

  it("EventView shows EventEnded on expired error", async () => {
    vi.mocked(api.getEvent).mockRejectedValue(new api.ApiError("expired"));
    render(<EventView slug="old" />);
    expect(await screen.findByRole("heading", { name: HEADING })).toBeInTheDocument();
    expect(screen.getByText(BODY)).toBeInTheDocument();
    expect(screen.queryByText(/having trouble connecting/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /try again/i })).not.toBeInTheDocument();
  });

  it("expired event hides Share and selfie buttons", async () => {
    vi.mocked(api.getEvent).mockRejectedValue(new api.ApiError("expired"));
    render(<EventView slug="old" />);
    await screen.findByRole("heading", { name: HEADING });
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByText(/selfie/i)).not.toBeInTheDocument();
  });

  it("switches to the ended screen when find-me answers expired", async () => {
    vi.mocked(api.getEvent).mockResolvedValue({ slug: "a", name: "Asha & Raj", expiresAt: null });
    vi.mocked(api.findMe).mockRejectedValue(new api.ApiError("expired"));
    render(<EventView slug="a" />);
    await userEvent.click(await screen.findByRole("button", { name: "Find my photos" }));
    await userEvent.click(screen.getByRole("button", { name: "shoot" }));
    expect(await screen.findByRole("heading", { name: HEADING })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Asha & Raj" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /share/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("uses the theme card and does not invent an event name", () => {
    const { container } = render(<EventEnded />);
    const card = container.querySelector(".card.fade-up");
    expect(card).not.toBeNull();
    expect(screen.getByRole("heading", { name: HEADING })).toBeInTheDocument();
    expect(screen.getByText(BODY)).toBeInTheDocument();
  });

  it("not-found path is unchanged", async () => {
    vi.mocked(api.getEvent).mockResolvedValue(null);
    render(<EventView slug="nope" />);
    expect(await screen.findByText(/couldn.t find this event/i)).toBeInTheDocument();
    expect(screen.queryByText(HEADING)).not.toBeInTheDocument();
  });
});

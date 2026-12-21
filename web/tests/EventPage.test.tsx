import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (orig) => {
  const actual = await orig<typeof import("@/lib/api")>();
  return { ...actual, getEvent: vi.fn(), warmUp: vi.fn().mockResolvedValue(undefined), findMe: vi.fn() };
});
vi.mock("@/components/Camera", () => ({ default: () => <div>camera</div> }));

import * as api from "@/lib/api";
import EventView from "@/components/EventView";

beforeEach(() => vi.clearAllMocks());

describe("EventView", () => {
  it("shows a friendly not-found state for unknown events", async () => {
    vi.mocked(api.getEvent).mockResolvedValue(null);
    render(<EventView slug="nope" />);
    expect(await screen.findByText(/couldn.t find this event/i)).toBeInTheDocument();
    expect(api.warmUp).toHaveBeenCalled();
  });

  it("shows the event name and privacy note", async () => {
    vi.mocked(api.getEvent).mockResolvedValue({ slug: "a", name: "Asha & Raj", expiresAt: null });
    render(<EventView slug="a" />);
    expect(await screen.findByRole("heading", { name: "Asha & Raj" })).toBeInTheDocument();
    expect(screen.getByText("Your selfie is processed instantly and never stored.")).toBeInTheDocument();
  });

  it("shows a friendly waking-up state while the API retries", async () => {
    vi.mocked(api.getEvent).mockImplementation((_slug, opts) => {
      opts?.onWaking?.();
      return new Promise(() => {});
    });
    render(<EventView slug="a" />);
    expect(await screen.findByText(/getting things ready/i)).toBeInTheDocument();
    expect(screen.queryByText(/having trouble connecting/i)).not.toBeInTheDocument();
  });

  it("shows a retryable error when the API is unreachable", async () => {
    vi.mocked(api.getEvent).mockRejectedValue(new api.ApiError("unavailable"));
    render(<EventView slug="a" />);
    expect(await screen.findByText(/having trouble connecting/i)).toBeInTheDocument();
  });
});

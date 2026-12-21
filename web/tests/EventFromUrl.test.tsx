import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (orig) => {
  const actual = await orig<typeof import("@/lib/api")>();
  return {
    ...actual,
    getEvent: vi.fn().mockResolvedValue({ slug: "ok", name: "Ok Event", expiresAt: null }),
    warmUp: vi.fn().mockResolvedValue(undefined),
    findMe: vi.fn(),
  };
});
vi.mock("@/components/Camera", () => ({ default: () => <div>camera</div> }));

import * as api from "@/lib/api";
import EventFromUrl from "@/components/EventFromUrl";

beforeEach(() => vi.clearAllMocks());

describe("EventFromUrl", () => {
  it("reads the slug from the URL", async () => {
    window.history.pushState({}, "", "/e/ok");
    render(<EventFromUrl />);
    expect(await screen.findByRole("heading", { name: "Ok Event" })).toBeInTheDocument();
    expect(api.getEvent).toHaveBeenCalledWith("ok", expect.anything());
  });

  it.each(["/e/%E0%A4%A", "/e/", "/e/_event", "/e"])("shows not-found for %s without calling getEvent", async (path) => {
    window.history.pushState({}, "", path);
    render(<EventFromUrl />);
    expect(await screen.findByText(/couldn.t find this event/i)).toBeInTheDocument();
    expect(api.getEvent).not.toHaveBeenCalled();
  });
});

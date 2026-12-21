import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AdminApp from "@/components/admin/AdminApp";
import { metadata } from "@/app/admin/page";
import { configureAdmin } from "@/lib/adminApi";
import { ADMIN_ERROR_COPY } from "@/lib/adminCopy";

type Imp = { state: string; total: number; done: number; failed: number; skipped: number; error: string | null } | null;
type Ev = {
  slug: string;
  name: string;
  photo_count: number;
  created_at: string;
  expires_at: string | null;
  ended_at: string | null;
  import: Imp;
};
const FUTURE = (days: number) => new Date(Date.now() + days * 86_400_000 - 3_600_000).toISOString();
const mk = (o: Partial<Ev> = {}): Ev => ({
  slug: "asha-raj",
  name: "Asha & Raj",
  photo_count: 0,
  created_at: new Date().toISOString(),
  expires_at: FUTURE(12),
  ended_at: null,
  import: null,
  ...o,
});
const imp = (o: Partial<NonNullable<Imp>> = {}): Imp => ({
  state: "running",
  total: 340,
  done: 120,
  failed: 0,
  skipped: 0,
  error: null,
  ...o,
});

const res = (body: unknown, status = 200) =>
  new Response(body === null ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Handler = (init: RequestInit) => Response | Promise<Response>;
let events: Ev[];
let handlers: Record<string, Handler>;
let fetchFn: ReturnType<typeof vi.fn> & ((p: string, i?: RequestInit) => Promise<Response>);
const calls = (prefix: string) => fetchFn.mock.calls.filter(([p, i]) => `${i.method ?? "GET"} ${p}`.startsWith(prefix));

beforeEach(() => {
  events = [];
  handlers = {};
  fetchFn = vi.fn(async (path: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${path}`;
    if (handlers[key]) return handlers[key](init);
    if (key === "GET /api/events") return res(events);
    return res({ error: "not_found" }, 404);
  });
  configureAdmin({ fetchFn });
  document.body.style.overflow = "";
});
afterEach(() => {
  vi.useRealTimers();
  configureAdmin({ fetchFn: undefined });
  vi.unstubAllEnvs();
});

const card = async (name: string) => within(await screen.findByRole("article", { name }));
async function fill(user: ReturnType<typeof userEvent.setup>, name = "Asha & Raj", link = "https://drive.google.com/drive/folders/abc123XYZ") {
  await user.type(screen.getByLabelText("Event name"), name);
  await user.type(screen.getByLabelText("Google Drive folder link"), link);
}

describe("page", () => {
  it("page sets noindex", () => {
    expect(metadata.robots).toEqual({ index: false, follow: false });
    expect(metadata.title).toBe("SpotMe admin");
  });
});

describe("create form", () => {
  it("create form validates name and drive link", async () => {
    const user = userEvent.setup();
    render(<AdminApp />);
    await user.click(screen.getByRole("button", { name: /create event/i }));
    expect(screen.getByText("Enter an event name.")).toBeInTheDocument();
    expect(screen.getByText("Paste the Google Drive folder link.")).toBeInTheDocument();
    expect(screen.getByLabelText("Event name")).toHaveAttribute("maxlength", "120");
    fireEvent.change(screen.getByLabelText("Event name"), { target: { value: "x".repeat(121) } });
    await user.type(screen.getByLabelText("Google Drive folder link"), "https://example.com/foo");
    await user.clear(screen.getByLabelText("Expires in (days)"));
    await user.type(screen.getByLabelText("Expires in (days)"), "400");
    await user.click(screen.getByRole("button", { name: /create event/i }));
    expect(screen.getByText(/120 characters/)).toBeInTheDocument();
    expect(screen.getByText("That doesn't look like a Google Drive folder link.")).toBeInTheDocument();
    expect(screen.getByText("Enter a number of days from 1 to 365.")).toBeInTheDocument();
    expect(calls("POST")).toHaveLength(0);
    expect(screen.getByLabelText("Expires in (days)")).toHaveAttribute("min", "1");
    expect(screen.getByText("Photos and the QR link are removed after this many days.")).toBeInTheDocument();
  });

  it("has default 30 days", () => {
    render(<AdminApp />);
    expect(screen.getByLabelText("Expires in (days)")).toHaveValue(30);
  });

  it("submitting creates the event then starts the import", async () => {
    const user = userEvent.setup();
    handlers["POST /api/events"] = () => {
      events = [mk()];
      return res({ slug: "asha-raj", name: "Asha & Raj", expires_at: FUTURE(30) }, 201);
    };
    handlers["POST /api/events/asha-raj/sync"] = () => {
      events = [mk({ import: imp({ state: "queued", total: 0, done: 0 }) })];
      return res({ job_id: "j" }, 202);
    };
    render(<AdminApp />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: /create event/i }));
    expect(await screen.findByRole("article", { name: "Asha & Raj" })).toBeInTheDocument();
    const order = fetchFn.mock.calls.map(([p, i]) => `${i.method ?? "GET"} ${p}`);
    expect(order.indexOf("POST /api/events")).toBeLessThan(order.indexOf("POST /api/events/asha-raj/sync"));
    expect(JSON.parse(calls("POST /api/events")[0][1].body)).toEqual({
      name: "Asha & Raj",
      drive_url: "https://drive.google.com/drive/folders/abc123XYZ",
      expires_in_days: 30,
    });
    expect(order[order.length - 1]).toBe("GET /api/events");
    expect(screen.getByLabelText("Event name")).toHaveValue("");
    expect(screen.getByLabelText("Google Drive folder link")).toHaveValue("");
    expect(screen.getByText(/The import has started/)).toBeInTheDocument();
  });

  it("create ok but sync fails keeps the event with a Start import button", async () => {
    const user = userEvent.setup();
    handlers["POST /api/events"] = () => {
      events = [mk()];
      return res({ slug: "asha-raj", name: "Asha & Raj", expires_at: FUTURE(30) }, 201);
    };
    handlers["POST /api/events/asha-raj/sync"] = () => res({ error: "job_start_failed" }, 502);
    render(<AdminApp />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: /create event/i }));
    const c = await screen.findByRole("article", { name: "Asha & Raj" });
    expect(within(c).getByRole("alert")).toHaveTextContent("Could not start the import. Try again in a minute.");
    expect(calls("DELETE")).toHaveLength(0);
    handlers["POST /api/events/asha-raj/sync"] = () => res({ job_id: "j" }, 202);
    await user.click(within(c).getByRole("button", { name: "Start import" }));
    expect(calls("POST /api/events/asha-raj/sync")).toHaveLength(2);
  });

  it("does not submit twice while in flight", async () => {
    const user = userEvent.setup();
    let release!: () => void;
    handlers["POST /api/events"] = () =>
      new Promise<Response>((r) => {
        release = () => r(res({ slug: "asha-raj", name: "Asha & Raj", expires_at: null }, 201));
      });
    handlers["POST /api/events/asha-raj/sync"] = () => res({ job_id: "j" }, 202);
    render(<AdminApp />);
    await fill(user);
    const btn = screen.getByRole("button", { name: /create event/i });
    await user.click(btn);
    expect(screen.getByRole("button", { name: /creating/i })).toBeDisabled();
    await user.keyboard("{Enter}");
    await user.click(screen.getByRole("button", { name: /creating/i }));
    const creates = () => calls("POST /api/events").filter(([p]) => p === "/api/events");
    expect(creates()).toHaveLength(1);
    await act(async () => release());
    expect(await screen.findByRole("button", { name: /create event/i })).toBeEnabled();
    expect(creates()).toHaveLength(1);
  });

  it("shows create errors inline and keeps the form values", async () => {
    const user = userEvent.setup();
    handlers["POST /api/events"] = () => res({ error: "bad_drive_link" }, 400);
    render(<AdminApp />);
    await fill(user);
    await user.click(screen.getByRole("button", { name: /create event/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That doesn't look like a Google Drive folder link.");
    expect(screen.getByLabelText("Event name")).toHaveValue("Asha & Raj");
    expect(calls("POST /api/events/")).toHaveLength(0);
  });
});

describe("event cards", () => {
  it("shows name, photos, expiry and chip", async () => {
    events = [mk({ photo_count: 7, import: imp({ state: "done", total: 7, done: 7 }) })];
    render(<AdminApp />);
    const c = await card("Asha & Raj");
    expect(await screen.findByText(/7 photos · Expires in 12 days/)).toBeInTheDocument();
    expect(c.getByText("Done")).toBeInTheDocument();
  });

  it.each([
    [mk({ expires_at: new Date(Date.now() + 5 * 3_600_000).toISOString() }), /Expires today/, "Not started"],
    [mk({ import: imp({ state: "failed", error: "x" }) }), /Expires in 12 days/, "Failed"],
    [mk({ import: imp() }), /Expires in 12 days/, "Importing"],
  ])("expiry text and chip %#", async (ev, text, chip) => {
    events = [ev];
    render(<AdminApp />);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect((await card("Asha & Raj")).getByText(chip)).toBeInTheDocument();
  });

  it("expired events show ended and hide Sync, Extend and Share", async () => {
    events = [mk({ ended_at: new Date().toISOString(), expires_at: FUTURE(-2), import: imp({ state: "done" }) })];
    render(<AdminApp />);
    const c = await card("Asha & Raj");
    expect(await c.findAllByText("Ended")).not.toHaveLength(0);
    expect(c.queryByRole("button", { name: /sync|start import/i })).toBeNull();
    expect(c.queryByRole("button", { name: /extend/i })).toBeNull();
    expect(c.queryByRole("button", { name: "Share" })).toBeNull();
    expect(c.queryByRole("progressbar")).toBeNull();
    expect(c.getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("an event past its expiry without ended_at also counts as ended", async () => {
    events = [mk({ expires_at: FUTURE(-3) })];
    render(<AdminApp />);
    const c = await card("Asha & Raj");
    expect((await c.findAllByText("Ended")).length).toBeGreaterThan(0);
    expect(c.queryByRole("button", { name: /extend/i })).toBeNull();
  });

  it("Sync again is disabled while an import runs", async () => {
    events = [mk({ import: imp({ state: "running" }) })];
    render(<AdminApp />);
    expect(await within(await screen.findByRole("article", { name: "Asha & Raj" })).findByRole("button", { name: "Sync again" })).toBeDisabled();
  });

  it("Sync again calls sync then refreshes; import_running shows copy", async () => {
    const user = userEvent.setup();
    events = [mk({ import: imp({ state: "done", total: 5, done: 5 }) })];
    handlers["POST /api/events/asha-raj/sync"] = () => res({ error: "import_running" }, 409);
    render(<AdminApp />);
    const c = await card("Asha & Raj");
    await user.click(await c.findByRole("button", { name: "Sync again" }));
    expect(await c.findByRole("alert")).toHaveTextContent("An import is already running for this event.");
  });

  it("Extend sends days and shows confirmation", async () => {
    const user = userEvent.setup();
    events = [mk()];
    handlers["POST /api/events/asha-raj/extend"] = () => res({ expires_at: FUTURE(19) });
    render(<AdminApp />);
    const c = await card("Asha & Raj");
    await user.click(await c.findByRole("button", { name: "Extend +7 days" }));
    expect(JSON.parse(calls("POST /api/events/asha-raj/extend")[0][1].body)).toEqual({ days: 7 });
    expect(await c.findByText("Extended by 7 days.")).toBeInTheDocument();
    await user.click(c.getByRole("button", { name: "Extend +30 days" }));
    expect(JSON.parse(calls("POST /api/events/asha-raj/extend")[1][1].body)).toEqual({ days: 30 });
  });

  it("Share uses the guest origin, not the admin origin", async () => {
    vi.stubEnv("NEXT_PUBLIC_GUEST_ORIGIN", "https://guest.example.dev");
    const user = userEvent.setup();
    events = [mk()];
    render(<AdminApp />);
    await user.click(await within(await screen.findByRole("article", { name: "Asha & Raj" })).findByRole("button", { name: "Share" }));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText("https://guest.example.dev/e/asha-raj")).toBeInTheDocument();
    expect(await within(dlg).findByRole("img", { name: /QR code/ })).toBeInTheDocument();
  });
});

describe("delete", () => {
  it("delete asks for confirmation naming the event; Cancel does nothing", async () => {
    const user = userEvent.setup();
    events = [mk({ name: "Asha & Raj" })];
    render(<AdminApp />);
    await user.click(await within(await screen.findByRole("article", { name: "Asha & Raj" })).findByRole("button", { name: "Delete" }));
    const dlg = screen.getByRole("alertdialog");
    expect(dlg).toHaveTextContent(
      "Delete “Asha & Raj”? This permanently removes its photos and its QR link. This cannot be undone.",
    );
    expect(within(dlg).getByRole("button", { name: "Cancel" })).toHaveFocus();
    await user.click(within(dlg).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(calls("DELETE")).toHaveLength(0);
    expect(screen.getByRole("article", { name: "Asha & Raj" })).toBeInTheDocument();
  });

  it("Escape cancels and Tab stays inside the dialog", async () => {
    const user = userEvent.setup();
    events = [mk()];
    render(<AdminApp />);
    await user.click(await within(await screen.findByRole("article", { name: "Asha & Raj" })).findByRole("button", { name: "Delete" }));
    const dlg = screen.getByRole("alertdialog");
    await user.tab();
    expect(within(dlg).getByRole("button", { name: "Delete" })).toHaveFocus();
    await user.tab();
    expect(within(dlg).getByRole("button", { name: "Cancel" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(calls("DELETE")).toHaveLength(0);
  });

  it("confirming deletes and refreshes the list", async () => {
    const user = userEvent.setup();
    events = [mk()];
    handlers["DELETE /api/events/asha-raj"] = () => {
      events = [];
      return res(null, 204);
    };
    render(<AdminApp />);
    await user.click(await within(await screen.findByRole("article", { name: "Asha & Raj" })).findByRole("button", { name: "Delete" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("No events yet. Create your first one above.")).toBeInTheDocument();
    expect(screen.getByText("Deleted “Asha & Raj”.")).toBeInTheDocument();
  });

  it("delete failure keeps the dialog open with the copy", async () => {
    const user = userEvent.setup();
    events = [mk()];
    handlers["DELETE /api/events/asha-raj"] = () => res({ error: "storage_delete_failed" }, 502);
    render(<AdminApp />);
    await user.click(await within(await screen.findByRole("article", { name: "Asha & Raj" })).findByRole("button", { name: "Delete" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete" }));
    expect(await within(screen.getByRole("alertdialog")).findByRole("alert")).toHaveTextContent(
      "Could not delete the photos. Nothing was removed; try again.",
    );
  });
});

describe("progress", () => {
  const bar = () => screen.findByRole("progressbar");
  it("progress bar shows imported of total", async () => {
    events = [mk({ import: imp({ total: 340, done: 100, skipped: 15, failed: 5 }) })];
    render(<AdminApp />);
    const b = await bar();
    expect(b).toHaveAttribute("aria-valuemin", "0");
    expect(b).toHaveAttribute("aria-valuemax", "340");
    expect(b).toHaveAttribute("aria-valuenow", "120");
    expect(screen.getByText("Imported 100 of 340, 5 failed, 15 skipped")).toBeInTheDocument();
  });

  it("label omits zero failed/skipped", async () => {
    events = [mk({ import: imp({ total: 340, done: 120 }) })];
    render(<AdminApp />);
    await bar();
    expect(screen.getByText("Imported 120 of 340")).toBeInTheDocument();
  });

  it("a finished fully-skipped re-sync is at 100%", async () => {
    events = [mk({ import: imp({ state: "done", total: 5, done: 0, skipped: 5 }) })];
    render(<AdminApp />);
    const b = await bar();
    expect(b).toHaveAttribute("aria-valuenow", "5");
    expect(b).toHaveAttribute("aria-valuemax", "5");
    expect(screen.getByText("Imported 0 of 5, 5 skipped")).toBeInTheDocument();
  });

  it("total 0 is indeterminate while queued and hidden when done", async () => {
    events = [mk({ import: imp({ state: "queued", total: 0, done: 0 }) })];
    const { unmount } = render(<AdminApp />);
    const b = await bar();
    expect(b).not.toHaveAttribute("aria-valuenow");
    unmount();
    events = [mk({ import: imp({ state: "done", total: 0, done: 0 }) })];
    render(<AdminApp />);
    await screen.findByRole("article", { name: "Asha & Raj" });
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("not-shared error shows the fix instructions", async () => {
    const msg = "Folder is not shared. Set it to 'anyone with the link' and sync again.";
    events = [mk({ import: imp({ state: "failed", total: 0, done: 0, error: msg }) })];
    render(<AdminApp />);
    expect(await screen.findByText(msg)).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
  });

  it("renders the job error as text, never HTML", async () => {
    const evil = '<img src=x onerror="alert(1)"> <b>bold</b>';
    events = [mk({ import: imp({ state: "failed", total: 0, done: 0, error: evil }) })];
    const { container } = render(<AdminApp />);
    expect(await screen.findByText(evil)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
  });
});

describe("polling", () => {
  const flush = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
  const gets = () => calls("GET /api/events").length;

  it("progress bar polls every 3s and stops polling when done", async () => {
    vi.useFakeTimers();
    events = [mk({ import: imp({ total: 10, done: 2 }) })];
    render(<AdminApp />);
    await flush(0);
    expect(gets()).toBe(1);
    await flush(3000);
    expect(gets()).toBe(2);
    events = [mk({ import: imp({ state: "done", total: 10, done: 10 }) })];
    await flush(3000);
    expect(gets()).toBe(3);
    expect(screen.getByText("Imported 10 of 10")).toBeInTheDocument();
    await flush(30_000);
    expect(gets()).toBe(3);
  });

  it("does not poll when nothing is active", async () => {
    vi.useFakeTimers();
    events = [mk({ import: imp({ state: "done", total: 1, done: 1 }) })];
    render(<AdminApp />);
    await flush(0);
    await flush(20_000);
    expect(gets()).toBe(1);
  });

  it("never has two list requests in flight", async () => {
    vi.useFakeTimers();
    events = [mk({ import: imp() })];
    let inFlight = 0;
    let max = 0;
    handlers["GET /api/events"] = async () => {
      inFlight++;
      max = Math.max(max, inFlight);
      await new Promise((r) => setTimeout(r, 8000));
      inFlight--;
      return res(events);
    };
    render(<AdminApp />);
    await flush(0);
    await flush(40_000);
    expect(max).toBe(1);
  });

  it("backs off to 10s after 3 consecutive errors", async () => {
    vi.useFakeTimers();
    events = [mk({ import: imp() })];
    render(<AdminApp />);
    await flush(0);
    handlers["GET /api/events"] = () => res({ error: "x" }, 500);
    await flush(3000); // error 1
    await flush(3000); // error 2
    await flush(3000); // error 3
    const after3 = gets();
    expect(after3).toBe(4);
    expect(screen.getByRole("alert")).toHaveTextContent("Can't reach the server. Check your connection.");
    await flush(9000);
    expect(gets()).toBe(after3);
    await flush(1000);
    expect(gets()).toBe(after3 + 1);
    handlers["GET /api/events"] = () => res(events);
    await flush(10_000);
    await flush(3000);
    expect(gets()).toBe(after3 + 3);
  });

  it("stops polling on unmount", async () => {
    vi.useFakeTimers();
    events = [mk({ import: imp() })];
    const { unmount } = render(<AdminApp />);
    await flush(0);
    await flush(3000);
    const n = gets();
    unmount();
    await flush(30_000);
    expect(gets()).toBe(n);
  });
});

describe("error copy", () => {
  it.each([
    ["bad_drive_link", "That doesn't look like a Google Drive folder link."],
    ["import_running", "An import is already running for this event."],
    ["expired", "This event has ended."],
    ["no_drive_folder", "This event has no Drive folder set."],
    ["job_start_failed", "Could not start the import. Try again in a minute."],
    ["job_runner_not_configured", "Could not start the import. Try again in a minute."],
    ["forbidden", "Admin access isn't set up correctly. Check the Cloudflare Access settings."],
    ["unauthorized", "Admin access isn't set up correctly. Check the Cloudflare Access settings."],
    ["admin_not_configured", "Admin access isn't set up correctly. Check the Cloudflare Access settings."],
    ["storage_delete_failed", "Could not delete the photos. Nothing was removed; try again."],
    ["invalid_request", "Please check the form values."],
    ["unavailable", "Can't reach the server. Check your connection."],
  ] as const)("maps %s", (code, text) => {
    expect(ADMIN_ERROR_COPY[code]).toBe(text);
  });

  it("unavailable on first load shows the connection message", async () => {
    handlers["GET /api/events"] = () => {
      throw new TypeError("offline");
    };
    render(<AdminApp />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach the server. Check your connection.");
  });
});

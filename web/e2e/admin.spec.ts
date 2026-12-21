import { expect, test, type Page, type Route } from "@playwright/test";

// The admin Worker/Access are not available locally: /api/events is fully mocked in the browser.
type Ev = Record<string, unknown>;
const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

async function mockAdminApi(page: Page, state: { events: Ev[]; polls: number }) {
  await page.route("**/api/events**", async (route) => {
    const req = route.request();
    const { pathname } = new URL(req.url());
    const m = req.method();
    if (pathname === "/api/events" && m === "GET") {
      state.polls += 1;
      return json(route, state.events);
    }
    if (pathname === "/api/events" && m === "POST") {
      const body = req.postDataJSON();
      state.events = [
        {
          slug: "asha-raj", name: body.name, photo_count: 0, created_at: new Date().toISOString(),
          expires_at: new Date(Date.now() + 30 * 864e5 - 36e5).toISOString(), ended_at: null, import: null,
        },
      ];
      return json(route, { slug: "asha-raj", name: body.name, expires_at: state.events[0].expires_at }, 201);
    }
    if (pathname.endsWith("/sync") && m === "POST") {
      state.events[0].import = { state: "running", total: 10, done: 4, failed: 0, skipped: 0, error: null };
      return json(route, { job_id: "j1" }, 202);
    }
    if (m === "DELETE") {
      state.events = [];
      return route.fulfill({ status: 204 });
    }
    return json(route, { error: "not_found" }, 404);
  });
}

test("admin: create, watch import finish, share QR, delete", async ({ page }) => {
  const state = { events: [] as Ev[], polls: 0 };
  await mockAdminApi(page, state);
  await page.goto("/admin");
  await expect(page.getByRole("heading", { level: 1, name: "SpotMe admin" })).toBeVisible();
  await expect(page.getByText("No events yet")).toBeVisible();

  await page.getByLabel("Event name").fill("Asha & Raj");
  await page.getByLabel("Google Drive folder link").fill("https://drive.google.com/drive/folders/abc123XYZ");
  await page.getByRole("button", { name: /create event/i }).click();

  const card = page.getByRole("article", { name: "Asha & Raj" });
  await expect(card.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "4");
  await expect(card.getByText("Imported 4 of 10")).toBeVisible();

  state.events[0].import = { state: "done", total: 10, done: 10, failed: 0, skipped: 0, error: null };
  state.events[0].photo_count = 10;
  await expect(card.getByText("Done")).toBeVisible({ timeout: 8000 });
  await expect(card.getByText("10 photos")).toBeVisible();

  await card.getByRole("button", { name: "Share" }).click();
  const dlg = page.getByRole("dialog");
  await expect(dlg.getByRole("img", { name: /QR code/ }).locator("svg")).toBeVisible();
  await dlg.getByRole("button", { name: "Close" }).click();

  await card.getByRole("button", { name: "Delete" }).click();
  const confirm = page.getByRole("alertdialog");
  await expect(confirm).toContainText("Delete “Asha & Raj”?");
  await confirm.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("No events yet")).toBeVisible();
});

import { expect, test, type Page } from "@playwright/test";
import { unzipSync } from "fflate";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const SLUG = "e2e-test";
const MATCHING = 30; // seeded with the fake engine's face vector
const OTHER = 5; // different vector: must never show up
const SELFIE = resolve(__dirname, "../../api/tests/fixtures/faces/obama_2012.jpg");

async function takeSelfie(page: Page) {
  await page.goto(`/e/${SLUG}`);
  await expect(page.getByRole("heading", { level: 1, name: "E2E Test Event" })).toBeVisible();
  await expect(page.getByText("Your selfie is processed instantly and never stored.")).toBeVisible();
  await page.getByRole("button", { name: "Find my photos" }).click();
  const take = page.getByRole("button", { name: "Take photo" });
  await expect(take).toBeVisible();
  // wait until the fake camera is actually producing frames
  await expect.poll(() => page.evaluate(() => document.querySelector("video")?.videoWidth ?? 0)).toBeGreaterThan(0);
  await take.click();
}

const thumbs = (page: Page) => page.getByRole("img", { name: /^Photo \d+ of \d+$/ });

test("selfie → grid shows N thumbnails → pagination → download button enabled", async ({ page }) => {
  await takeSelfie(page);

  await expect(page.getByRole("heading", { name: `${MATCHING} photos found` })).toBeVisible();
  await expect(page.getByText(`${MATCHING + OTHER} photos found`)).toHaveCount(0);

  // page 1: 24 thumbnails, all actually loaded from the photo server
  await expect(thumbs(page)).toHaveCount(24);
  await expect(page.getByText("Page 1 of 2")).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => [...document.images].filter((i) => i.complete && i.naturalWidth > 0).length))
    .toBe(24);

  // page 2: the remaining 6
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Page 2 of 2")).toBeVisible();
  await expect(thumbs(page)).toHaveCount(MATCHING - 24);
  await expect(page.getByRole("button", { name: "Next" })).toBeDisabled();

  await page.getByRole("button", { name: "Previous" }).click();
  await expect(page.getByText("Page 1 of 2")).toBeVisible();
  await expect(thumbs(page)).toHaveCount(24);

  // lightbox opens and closes with Esc
  await page.getByRole("button", { name: "Open photo 1 of 30" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  // download all: a ZIP with every matching photo
  const dl = page.getByRole("button", { name: `Download all (${MATCHING})` });
  await expect(dl).toBeEnabled();
  const [download] = await Promise.all([page.waitForEvent("download"), dl.click()]);
  expect(download.suggestedFilename()).toBe("spotme-photos.zip");
  const path = await download.path();
  const entries = Object.keys(unzipSync(new Uint8Array(readFileSync(path))));
  expect(entries).toHaveLength(MATCHING);
  await expect(page.getByText("Downloaded")).toBeVisible();
  await expect(dl).toBeEnabled();
});

test("unknown event shows not-found page", async ({ page }) => {
  await page.goto("/e/no-such-event");
  await expect(page.getByRole("heading", { name: /couldn.t find|not found/i })).toBeVisible();
  await expect(page.getByRole("button", { name: "Find my photos" })).toHaveCount(0);
});

test("retake returns to camera", async ({ page }) => {
  await takeSelfie(page);
  await expect(page.getByRole("heading", { name: `${MATCHING} photos found` })).toBeVisible();
  await page.getByRole("button", { name: "Try another selfie" }).click();
  await expect(page.getByRole("button", { name: "Take photo" })).toBeVisible();
  await expect(page.getByLabel("Live camera preview")).toBeVisible();
});

test("file upload fallback finds photos", async ({ page }) => {
  await page.goto(`/e/${SLUG}`);
  await page.getByRole("button", { name: "Find my photos" }).click();
  await page.getByLabel("Upload a selfie").setInputFiles(SELFIE);
  await expect(page.getByRole("heading", { name: `${MATCHING} photos found` })).toBeVisible();
  await expect(thumbs(page)).toHaveCount(24);
});

test("works at a 375x812 mobile viewport without horizontal scroll", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const noOverflow = () =>
    page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  await takeSelfie(page);
  await expect(page.getByRole("heading", { name: `${MATCHING} photos found` })).toBeVisible();
  expect(await noOverflow()).toBe(true);
  await expect(page.getByRole("button", { name: `Download all (${MATCHING})` })).toBeVisible();
});

test("PWA manifest and icons are served and linked", async ({ page, request }) => {
  await page.goto(`/e/${SLUG}`);
  await expect(page.locator('link[rel="manifest"]')).toHaveAttribute("href", "/manifest.webmanifest");
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute("content", "#faf9f5");
  await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveCount(1);
  const res = await request.get("/manifest.webmanifest");
  expect(res.ok()).toBe(true);
  const m = await res.json();
  expect(m).toMatchObject({ name: "SpotMe", start_url: "/", display: "standalone" });
  const sizes = m.icons.map((i: { sizes: string; purpose: string }) => `${i.sizes}:${i.purpose}`);
  expect(sizes).toEqual(expect.arrayContaining(["192x192:any", "512x512:any", "512x512:maskable"]));
  for (const i of m.icons) expect((await request.get(i.src)).ok()).toBe(true);
});

test("share dialog shows a QR code", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(`/e/${SLUG}`);
  const share = page.getByRole("button", { name: "Share this event" });
  await share.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.locator("svg")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Copy link" })).toBeVisible();
  if (process.env.SHOT_DIR) await page.waitForTimeout(800);
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/share-375.png` });
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(share).toBeFocused();
});

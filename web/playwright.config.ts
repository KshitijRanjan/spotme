import { defineConfig, devices } from "@playwright/test";
import { existsSync } from "node:fs";
import { resolve } from "node:path";

// One command from web/: `npm run e2e` (see scripts/e2e.mjs). Prerequisite: Postgres with the
// pgvector extension reachable at E2E_DATABASE_URL (default postgresql://postgres@localhost:5432/spotme_e2e).
const dbUrl = process.env.E2E_DATABASE_URL ?? "postgresql://postgres@localhost:5432/spotme_e2e";
const venvPy = resolve(__dirname, "../api/.venv/bin/python");
const py = process.env.E2E_PYTHON ?? (existsSync(venvPy) ? venvPy : "python");
const WEB = "http://127.0.0.1:3000";
const API = "http://127.0.0.1:8000";
const PHOTOS = "http://127.0.0.1:9000";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: WEB,
    trace: "retain-on-failure",
    permissions: ["camera"],
    launchOptions: {
      args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
    },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `"${py}" -m uvicorn spotme.main:app --host 127.0.0.1 --port 8000`,
      cwd: "../api",
      url: `${API}/health`,
      reuseExistingServer: !process.env.CI,
      env: {
        SPOTME_ENGINE: "fake",
        DATABASE_URL: dbUrl,
        ALLOWED_ORIGINS: WEB,
        PUBLIC_BASE_URL: PHOTOS,
        RATE_LIMIT: "1000/minute",
      },
    },
    {
      command: `"${py}" scripts/serve_photos.py --dir ../.e2e-photos --port 9000`,
      cwd: "../api",
      url: `${PHOTOS}/healthz`,
      reuseExistingServer: !process.env.CI,
    },
    {
      command: "node scripts/serve-export.mjs 3000",
      url: WEB,
      reuseExistingServer: !process.env.CI,
    },
  ],
});

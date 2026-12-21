// One-command e2e: `npm run e2e` (from web/).
// Prerequisite: Postgres with the pgvector extension available, reachable at E2E_DATABASE_URL
// (default postgresql://postgres@localhost:5432/spotme_e2e; the database is created if missing).
// Steps: create DB + migrate + seed the test event + local photos, build the web export against
// the e2e API URL, then run Playwright (which starts the API, photo server and export server).
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

const web = fileURLToPath(new URL("..", import.meta.url));
const api = fileURLToPath(new URL("../../api", import.meta.url));
const photos = fileURLToPath(new URL("../../.e2e-photos", import.meta.url));
const venvPy = `${api}/.venv/bin/python`;
const py = process.env.E2E_PYTHON ?? (existsSync(venvPy) ? venvPy : "python");
const dbUrl = process.env.E2E_DATABASE_URL ?? "postgresql://postgres@localhost:5432/spotme_e2e";
const env = { ...process.env, E2E_DATABASE_URL: dbUrl, E2E_PYTHON: py };

function run(cmd, args, opts = {}) {
  const r = spawnSync(cmd, args, { stdio: "inherit", env, shell: false, ...opts });
  if (r.status !== 0) process.exit(r.status ?? 1);
}

run(py, ["scripts/seed_test_event.py", "--ensure-db", "--database-url", dbUrl, "--dir", photos], { cwd: api });
if (!process.env.E2E_SKIP_BUILD) {
  run("npx", ["next", "build"], {
    cwd: web,
    env: { ...env, NEXT_PUBLIC_API_URL: "http://127.0.0.1:8000" },
  });
}
run("npx", ["playwright", "test", ...process.argv.slice(2)], { cwd: web });

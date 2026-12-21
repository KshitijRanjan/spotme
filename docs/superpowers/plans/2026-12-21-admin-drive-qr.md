# SpotMe: theme, QR share, admin page, Drive import, auto-expiry — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the owner create an event from a web admin page by typing a name and pasting a Google Drive folder link; guests reach the event by QR code; photos are copied into R2 and indexed; each event deletes itself after its chosen number of days. The app gets a claude.ai-style look.

**Architecture:** Guest site (static Next.js on Cloudflare Worker `spotme`, unchanged route `/e/<slug>`) and a second Worker `spotme-admin` behind Cloudflare Access that serves the admin UI and proxies `/api/*` to Cloud Run adding `X-Admin-Secret`. Cloud Run API gains an `/admin/*` router. Imports run as a Cloud Run Job (`spotme-import`, same image) that reads Drive with an API key, downsizes, writes R2, embeds faces and records progress in `import_jobs`. A daily Cloud Scheduler triggers Cloud Run Job `spotme-expire`.

**Tech Stack:** existing (FastAPI, psycopg/pgvector, boto3 R2, Next.js static export, vitest, Playwright, GitHub Actions) plus Drive API v3 over `requests`/`httpx` (no Google client library), `qrcode` (MIT) for QR SVG, self-hosted Newsreader + Inter fonts, Cloudflare Workers (wrangler) for the admin proxy.

**Spec:** `docs/superpowers/specs/2026-12-21-admin-drive-qr-design.md` (approved 2026-12-21). Existing revamp spec/plan: `docs/superpowers/specs/2026-12-21-spotme-revamp-design.md`, `docs/superpowers/plans/2026-12-21-spotme-revamp.md`.

## Global Constraints

- Selfies are never stored (processed in memory only). Max selfie upload 10 MB; allowed types jpeg/png/webp/heic/heif.
- Pagination stays 24 photos per page; web stays a static export (`output: "export"`).
- No secret in the repo, in browser code, or in logs: Drive API key, `ADMIN_SECRET`, R2 keys, DB URL live only in Secret Manager / Worker secrets. `/admin/*` is disabled (404) when `ADMIN_SECRET` is unset; compare with `hmac.compare_digest`.
- Face weights stay AuraFace + YuNet only (InsightFace pretrained weights forbidden).
- Drive client uses an API key only (no OAuth); original images are downsized to max 2560 px (longest side) before storing; thumbnails 400 px as today. Files over 40 MB or non-image MIME types are skipped (counted, never fatal).
- Expiry is per event (`expires_in_days`, default 30); guests get `410 {"error":"expired"}` after `expires_at`; purge deletes R2 prefix `events/<slug>/`, photos, faces, then sets `ended_at`.
- GCP: project `wedding-management-480322`, region `europe-west3`; SpotMe resources are prefixed `spotme-`; Cloud Run Jobs bill only while running; stay on free tiers (Scheduler free tier = 3 jobs).
- Theme: warm paper background, terracotta accent, near-black ink, serif headings (Newsreader), sans UI (Inter), self-hosted; motion honours `prefers-reduced-motion`; no Claude name, logo, or proprietary fonts.
- Cloudflare Access cannot protect a path on `workers.dev`: admin UI must be a separate Worker; the public guest Worker must never contain the admin secret.
- Every task keeps the existing suites green: api pytest (`TEST_DATABASE_URL=postgresql://postgres@localhost:5433/spotme_test`), ruff, web lint + vitest + build, Playwright e2e (`npm run e2e`).
- Branch `revamp` is deployed from `main`; commits on a feature branch `admin-drive-qr` cut from `main` (currently `caef08b`+), merged to `main` only with owner approval. Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

Failure modes the spec implies but no single task obviously covers (each has a test in the owning task):

1. Drive folder not shared / wrong link / deleted folder: clear error "folder not shared or not found", job `failed`, no partial silent success (Task 18, 20).
2. Drive folder containing sub-folders, Google Docs, shortcuts, videos, >1000 files (pagination via `nextPageToken`), duplicate file names: only images imported, unique R2 keys, counts add up (Task 18, 19).
3. Drive rate limit / quota (403 `rateLimitExceeded`, 429, 5xx): backoff and continue; one bad file never aborts the batch (Task 18, 19).
4. Double-click "Sync" / two imports for one event: second request is rejected (409), no duplicate photos on re-sync (idempotent by Drive file id) (Task 17, 19, 20).
5. Event deleted or expired while an import runs, or guest opens an expired/ended event: no crash, 410 page, no orphan R2 objects (Task 19, 21).
6. Admin endpoints without/with wrong secret, secret unset, Worker proxy leaking the secret to the browser (Task 20, 23).

---

### Task 15: Theme tokens, fonts, and restyle of guest screens

**Files:**
- Create: `web/app/theme.css`, `web/public/fonts/` (self-hosted Newsreader + Inter `woff2`, OFL licences in `web/public/fonts/LICENSES.md`)
- Modify: `web/app/layout.tsx`, `web/app/globals.css`, component CSS modules under `web/components/`
- Test: `web/tests/theme.test.tsx`

**Interfaces:**
- Produces: CSS custom properties on `:root` (`--bg`, `--surface`, `--ink`, `--muted`, `--accent`, `--accent-hover`, `--line`, `--radius`, `--font-serif`, `--font-sans`, `--ease`, `--dur`); utility classes `.btn`, `.btn-primary`, `.btn-secondary`, `.card`, `.fade-up` used by later tasks; keeps existing class names working.

- [ ] **Step 1: Write failing test** `theme.test.tsx`: `theme tokens exist on :root` (reads `theme.css` via `?raw` import, asserts each token above is defined); `layout preloads both fonts with font-display swap` (asserts `@font-face` rules and `font-display: swap`); `fade-up animation disabled under prefers-reduced-motion` (asserts the media query block in CSS text).
- [ ] **Step 2: Run** `cd web && npx vitest run tests/theme.test.tsx` → FAIL (file missing).
- [ ] **Step 3: Implement** tokens (paper `#faf9f5`, surface `#ffffff`, ink `#1f1e1d`, muted `#6b6a68`, accent terracotta `#c96442`, accent-hover `#b5563a`, line `#e8e6dc`, radius 14px), `@font-face` with `font-display: swap`, headings use `--font-serif`, body `--font-sans`; `.fade-up` (opacity+translateY 8px, 240 ms, `--ease`), button press scale 0.98; restyle Camera, ResultsGrid, Lightbox, states, DownloadAll CSS to the tokens. Do not change component logic or test ids/labels.
- [ ] **Step 4: Run** `npm run lint && npm test && npm run build` → all pass, build output pristine; run `npm run e2e` once → pass; take Playwright screenshots at 375x812 of event page, results, error state into the task report (not committed).
- [ ] **Step 5: Commit** `web: claude-style theme tokens and fonts`.

### Task 16: Share button with QR code

**Files:**
- Create: `web/components/ShareDialog.tsx`, `web/components/ShareDialog.module.css`, `web/lib/qr.ts`
- Modify: `web/components/EventView.tsx` (Share button at the bottom of every event state), `web/package.json` (`qrcode` exact pin)
- Test: `web/tests/share.test.tsx`

**Interfaces:**
- Produces: `qrSvg(url: string): Promise<string>` (SVG markup, error-correction level M, quiet zone 4); `<ShareDialog url: string name: string onClose()>` (accessible modal: focus trap, Esc, return focus, scroll lock like `Lightbox`); `eventUrl(slug: string, origin = window.location.origin): string` → `${origin}/e/${slug}`.

- [ ] **Step 1: Write failing tests** `share.test.tsx`: `qrSvg returns an svg for the event url`; `share button opens dialog with QR, link and copy button`; `copy link writes the event url to the clipboard and announces "Link copied"`; `Share uses navigator.share when available`; `Download PNG produces a data/blob download named <slug>-qr.png`; `Esc closes dialog and focus returns to Share button`; `share button is present in idle, results and error states`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `qrSvg` with `qrcode`'s `toString({type:"svg"})`; PNG download by drawing the SVG to a canvas (white background, 1024 px); dialog copy: "Scan to find your photos" + event name; reuse focus-trap logic from `Lightbox` (extract a small shared hook `useModal` only if it removes duplication; do not change Lightbox behaviour).
- [ ] **Step 4: Run** web lint, tests, build, e2e (add one e2e assertion: Share opens a dialog containing an `svg`).
- [ ] **Step 5: Commit** `web: share dialog with QR code`.

### Task 17: Schema for expiry, Drive link and import progress

**Files:**
- Create: `api/migrations/003_admin_drive.sql`
- Modify: `api/spotme/repo.py`
- Test: `api/tests/test_repo_admin.py`

**Interfaces:**
- Consumes: `repo.Event`, `repo.create_event(conn, slug, name) -> UUID`, `repo.delete_event`.
- Produces: `events` gains `drive_folder_id text NULL`, `expires_at timestamptz NULL`, `ended_at timestamptz NULL`; table `import_jobs(id uuid pk, event_id uuid fk cascade, state text check in ('queued','running','done','failed'), total int default 0, done int default 0, failed int default 0, skipped int default 0, error text NULL, created_at, started_at, finished_at)`; photos gain `source_id text NULL` with `UNIQUE (event_id, source_id)`. `Event` dataclass adds `drive_folder_id: str | None`, `expires_at: datetime | None`, `ended_at: datetime | None`. New functions: `set_event_admin_fields(conn, event_id: UUID, drive_folder_id: str | None, expires_at: datetime | None) -> None`; `extend_event(conn, slug: str, days: int, now: datetime) -> datetime` (new `expires_at` = max(current, now) + days; clears `ended_at` only if data still exists, i.e. never un-ends); `class ImportAlreadyRunning(Exception)`; `start_import_job(conn, event_id: UUID) -> UUID` (raises `ImportAlreadyRunning` when a `queued`/`running` job exists; reaps jobs stuck `running` > 6 h as `failed`); `update_import_job(conn, job_id: UUID, **fields) -> None` (only known columns); `latest_import_job(conn, event_id: UUID) -> ImportJob | None` (dataclass of the columns); `expired_events(conn, now: datetime) -> list[Event]` (`expires_at <= now AND ended_at IS NULL`); `mark_ended(conn, event_id: UUID, now: datetime) -> None`; `add_photo(..., source_id: str | None = None)`; `photo_exists_by_source(conn, event_id, source_id) -> bool`.

- [ ] **Step 1: Write failing tests**: `migration 003 applies on top of 001/002 and is idempotent`; `start_import_job rejects a second active job`; `stale running job is reaped and a new one can start`; `extend_event adds days from max(expires_at, now)`; `expired_events returns only unended events past expiry`; `add_photo with source_id dedupes on re-add`; `delete_event cascades import_jobs`.
- [ ] **Step 2: Run** `pytest -q tests/test_repo_admin.py` → FAIL.
- [ ] **Step 3: Implement** migration (all `IF NOT EXISTS`/`ADD COLUMN IF NOT EXISTS`, portable to PG16 and PG18) and the repo functions above.
- [ ] **Step 4: Run** full api suite + ruff → pass.
- [ ] **Step 5: Commit** `api: schema and repo for expiry, drive link and import jobs`.

### Task 18: Drive client

**Files:**
- Create: `api/spotme/drive.py`
- Modify: `api/spotme/config.py` (`drive_api_key` from `DRIVE_API_KEY`)
- Test: `api/tests/test_drive.py` (HTTP faked with `httpx.MockTransport`)

**Interfaces:**
- Produces: `parse_folder_id(url: str) -> str` (accepts `/drive/folders/<id>`, `?id=<id>`, `/u/0/folders/<id>`, bare id; raises `ValueError("not a drive folder link")`); `@dataclass(frozen=True) class DriveFile: id: str; name: str; mime: str; size: int | None`; `class DriveError(Exception): code: str` with codes `not_found|not_shared|quota|download_failed|too_large`; `class DriveClient: __init__(api_key: str, transport: httpx.BaseTransport | None = None, sleep=time.sleep, max_bytes: int = 40_000_000)`; `list_images(folder_id: str) -> Iterator[DriveFile]` (recursive through sub-folders with a visited set, `pageSize=1000`, follows `nextPageToken`, yields only `image/jpeg|png|webp|heic|heif`, skips shortcuts/Docs/videos); `download(file_id: str) -> bytes` (`alt=media`, streaming with the byte cap).
- Behaviour: 404 on the root folder → `DriveError("not_found")`; 403/404 `notFound`/`forbidden` on root → `not_shared`; 403 `rateLimitExceeded|userRateLimitExceeded`, 429 and 5xx retried with exponential backoff (max 5 tries, injectable `sleep`) then `quota`; `download` over cap → `too_large`.

- [ ] **Step 1: Write failing tests**: `parse_folder_id accepts the common link shapes` (parametrised, including trailing `?usp=sharing`), `parse_folder_id rejects file links and junk`; `list_images follows pagination across 3 pages`; `list_images recurses into sub-folders and ignores cycles`; `list_images skips docs shortcuts and videos`; `root folder 404 raises not_found; 403 forbidden raises not_shared`; `rate limit is retried then succeeds`; `rate limit forever raises quota after 5 tries`; `download enforces the byte cap`; `api key never appears in raised error messages`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** with `httpx` (already a dependency): `GET https://www.googleapis.com/drive/v3/files?q='<id>' in parents and trashed=false&fields=nextPageToken,files(id,name,mimeType,size)&key=...&pageSize=1000`; sub-folders are `application/vnd.google-apps.folder`; shortcuts are not followed.
- [ ] **Step 4: Run** api suite + ruff → pass.
- [ ] **Step 5: Commit** `api: google drive folder client`.

### Task 19: Import job (`spotme import-drive`) with progress and idempotency

**Files:**
- Modify: `api/spotme/cli.py` (new subcommand; reuse `_index_one` pieces), `api/spotme/images.py` (`downsize_original(data: bytes, max_side: int = 2560) -> tuple[bytes, str]`, JPEG re-encode quality 88, keeps EXIF orientation applied; HEIC → JPEG)
- Create: `api/spotme/importer.py`
- Test: `api/tests/test_importer.py`

**Interfaces:**
- Consumes: `DriveClient` (Task 18), `repo.start_import_job/update_import_job/photo_exists_by_source/add_photo(source_id=)` (Task 17), `Storage.put`, `FaceEngine.embed_faces`, `make_thumbnail`.
- Produces: `run_import(slug: str, *, pool, engine, storage, drive: DriveClient, job_id: UUID | None = None, now=datetime.utcnow) -> ImportSummary` (dataclass `total, imported, skipped, no_face, failed, error: str | None`). Object keys `events/<slug>/orig/<fileId>.jpg` and `events/<slug>/thumb/<fileId>.jpg` (Drive file id = unique, safe). Progress: `update_import_job` every 10 files and at the end; final state `done` (even if some files failed) or `failed` (folder error). Job aborts cleanly if the event disappears or `ended_at` is set. CLI: `spotme import-drive <slug> [--job-id <uuid>]` (reads `DRIVE_API_KEY`), exit code 0 when job `done`, 1 on `failed`.

- [ ] **Step 1: Write failing tests** with `FakeEngine`, `InMemoryStorage`, a fake `DriveClient`: `imports every listed image and records counts in import_jobs`; `re-running skips files already imported (idempotent by source_id)`; `new files added later are imported on sync`; `one failing download does not abort the batch and is counted failed`; `photo with no face is stored but counted no_face` (match existing CLI behaviour for no-face photos: decide by reading `cmd_index`; keep identical); `folder not_shared marks job failed with a friendly error`; `event deleted mid-import stops without error`; `originals are downsized to 2560 px and stored as jpeg`; `HEIC input becomes jpeg`; `second concurrent job raises ImportAlreadyRunning`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `run_import`: list files → total, for each file download → `downsize_original` → thumbnail → embed (large side per existing `INDEX_DET_MAX_SIDE` for indexing) → store → `add_photo`+faces in one transaction; retry nothing beyond what `DriveClient` does; wrap each file in try/except recording `failed`.
- [ ] **Step 4: Run** api suite + ruff → pass.
- [ ] **Step 5: Commit** `api: drive import job with progress and idempotency`.

### Task 20: Admin API

**Files:**
- Create: `api/spotme/admin.py`, `api/spotme/jobs.py`
- Modify: `api/spotme/routes.py` (mount router), `api/spotme/config.py` (`admin_secret` `ADMIN_SECRET`, `import_job_name` `CLOUD_RUN_IMPORT_JOB`), `api/spotme/main.py` (build runner)
- Test: `api/tests/test_admin.py`

**Interfaces:**
- Produces: `class JobRunner(Protocol): def run_import(self, slug: str, job_id: str) -> None`; `FakeJobRunner` (records calls; optional `fail_with`); `CloudRunJobRunner(job_name: str, token_provider: Callable[[], str] | None = None, transport=None)` calling `POST https://run.googleapis.com/v2/<job_name>:run` with overrides `containerOverrides[0].args = ["import-drive", slug, "--job-id", job_id]`, token from the metadata server (`http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token`, `Metadata-Flavor: Google`); `create_admin_router(settings: Settings, pool, runner: JobRunner) -> APIRouter` (all routes under `/admin`, dependency `require_admin` → 404 when `settings.admin_secret` is empty, 401 `{"error":"unauthorized"}` on missing/wrong `X-Admin-Secret`).
- Routes: `POST /admin/events {name: str (1-120), drive_url: str, expires_in_days: int (1-365, default 30)} -> 201 {slug, name, expires_at}` (random slug via existing generator; validates Drive link with `parse_folder_id` → 422 `{"error":"bad_drive_link"}`; does NOT start the import); `GET /admin/events -> [{slug,name,photo_count,expires_at,ended_at,import:{state,total,done,failed,skipped,error}|null}]`; `GET /admin/events/{slug}` same shape for one; `POST /admin/events/{slug}/sync -> 202 {job_id}` (creates job via `start_import_job`, calls `runner.run_import`; 409 `{"error":"import_running"}`; 410 when ended; on runner error marks job failed and returns 502 `{"error":"job_start_failed"}`); `POST /admin/events/{slug}/extend {days:int 1-365} -> {expires_at}`; `DELETE /admin/events/{slug} -> 204` (also `storage.delete_prefix`; needs storage dependency: add `storage` argument to `create_admin_router` via `create_app` wiring).
- CORS: admin routes are called server-to-server by the Worker; do not add admin origins to guest CORS.

- [ ] **Step 1: Write failing tests**: `admin routes 404 when ADMIN_SECRET unset`; `401 without secret and with wrong secret` (constant-time compare spy); `create event returns slug and expiry 30 days by default`; `bad drive link → 422`; `sync starts a job once and returns 409 on a second call`; `sync marks job failed and returns 502 when runner raises`; `list shows import progress and photo counts`; `extend moves expires_at`; `delete removes rows and R2 prefix`; `CloudRunJobRunner posts overrides and bearer token to the run endpoint` (MockTransport); `guest CORS does not allow X-Admin-Secret header`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** as above; `main.py` builds `CloudRunJobRunner` only when `CLOUD_RUN_IMPORT_JOB` is set, else `FakeJobRunner` is NOT used in production (admin sync returns 503 `job_runner_not_configured`).
- [ ] **Step 4: Run** api suite + ruff → pass.
- [ ] **Step 5: Commit** `api: admin endpoints and cloud run job runner`.

### Task 21: Expiry — guest 410, ended page, purge job

**Files:**
- Modify: `api/spotme/routes.py` (guest endpoints), `api/spotme/cli.py` (`purge-expired`), `web/lib/api.ts`, `web/components/EventView.tsx`, `web/components/states.tsx`
- Create: `api/spotme/expiry.py`, `web/components/EventEnded.tsx`
- Test: `api/tests/test_expiry.py`, `web/tests/ended.test.tsx`

**Interfaces:**
- Produces: guest `GET /events/{slug}` returns `{slug, name, expires_at}` (ISO or null); `GET /events/{slug}` and `POST …/find-me` return 410 `{"error":"expired"}` when `ended_at` is set or `expires_at <= now`; `expiry.purge_expired(pool, storage, now=...) -> list[str]` (slugs purged; per event: delete R2 prefix first, then photos/faces, then `mark_ended`; one failing event does not stop others; an event whose R2 delete fails is NOT marked ended); CLI `spotme purge-expired`; web `ApiError` code `expired`; `<EventEnded name>` friendly page ("This event has ended. Photos were removed to protect everyone's privacy.").

- [ ] **Step 1: Write failing tests**: api — `guest event endpoint returns 410 after expiry`, `find-me returns 410 for expired event`, `purge deletes objects rows and marks ended`, `purge continues past one failing event and leaves it unended`, `purge is a no-op for future events`, `import started after expiry is rejected` (admin sync 410); web — `EventView shows EventEnded on expired error`, `getEvent maps 410 to expired`, `expired event hides Share and selfie buttons`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** with a single helper `_is_expired(event, now)` used by guest routes and admin sync.
- [ ] **Step 4: Run** api + web suites, lint, build → pass.
- [ ] **Step 5: Commit** `expiry: 410 for ended events, purge command, ended page`.

### Task 22: Cloud Run Jobs, Scheduler, and deploy workflow (API side)

**Files:**
- Modify: `.github/workflows/deploy-api.yml`, `docs/runbook.md`
- Create: `docs/admin-setup.md` (owner one-time steps: enable Drive API, create restricted API key, secrets, Scheduler, IAM)

**Interfaces:**
- Consumes: image `europe-west3-docker.pkg.dev/wedding-management-480322/spotme/spotme-api:<sha>`, secrets `spotme-database-url`, `spotme-r2-*`, new `spotme-drive-api-key`, `spotme-admin-secret`.
- Produces: deploy workflow additionally runs `gcloud run jobs deploy spotme-import` (args default `import-drive`, memory 2Gi, cpu 2, task-timeout 6h, max-retries 0, service account `spotme-runtime`, same env/secrets plus `DRIVE_API_KEY`) and `gcloud run jobs deploy spotme-expire` (args `purge-expired`, timeout 30m); the service gets `ADMIN_SECRET` (secret) and `CLOUD_RUN_IMPORT_JOB=projects/wedding-management-480322/locations/europe-west3/jobs/spotme-import`. Docs list exact owner commands: `gcloud services enable drive.googleapis.com cloudscheduler.googleapis.com`; create API key restricted to Drive API; `gcloud secrets create` ×2; grant `spotme-runtime` `roles/secretmanager.secretAccessor` on the two new secrets and `roles/run.invoker`-equivalent `roles/run.jobsExecutorWithOverrides` (or `run.developer` scoped to job) on `spotme-import`; deployer gets permission to deploy jobs; Scheduler job `spotme-expire-daily` (`0 3 * * *`, time zone `Asia/Kolkata`) calling `https://run.googleapis.com/v2/projects/.../jobs/spotme-expire:run` with an OAuth service account `spotme-scheduler`.
- [ ] **Step 1:** Add workflow job steps and validate YAML (`python -c "import yaml…"` and `actionlint` if installable).
- [ ] **Step 2:** Write `docs/admin-setup.md` commands exactly; mark which are run by the owner vs the controller; no secret values.
- [ ] **Step 3:** Extend the CI `docker` job smoke test: `docker run … import-drive --help` and `purge-expired --help` exit 0.
- [ ] **Step 4:** Run local checks (YAML parse, api suite) → pass.
- [ ] **Step 5: Commit** `ci: cloud run jobs for import and expiry`. (Applying the cloud-side setup is performed by the controller with owner approval after review; not by the implementer.)

### Task 23: Admin Worker (proxy + assets) and Access wiring

**Files:**
- Create: `web/worker/admin-worker.ts`, `web/wrangler.admin.jsonc`, `web/tests/adminWorker.test.ts`
- Modify: `web/package.json` (`wrangler` exact pin as devDependency, script `deploy:admin`), `docs/admin-setup.md`

**Interfaces:**
- Produces: Worker `fetch(request, env: {ASSETS: Fetcher; API_BASE: string; ADMIN_SECRET: string}) -> Response`: `/api/*` → forwards to `${API_BASE}/admin/*` (method, JSON body, strips incoming `cookie`/`cf-access-*` headers, adds `X-Admin-Secret`), returns the API response with `cache-control: no-store`; any other path → `env.ASSETS.fetch(request)` with the same `_redirects` behaviour; `/api/*` requests without the `cf-access-jwt-assertion` header → 403 (defence in depth if Access is ever misconfigured); the secret never appears in a response body or header. `wrangler.admin.jsonc`: name `spotme-admin`, `main` worker, `assets.directory ./out`, `vars.API_BASE = https://spotme-api-otuslmqeuq-ey.a.run.app`, secret `ADMIN_SECRET` set via `wrangler secret put` (documented, never committed).

- [ ] **Step 1: Write failing tests** (vitest, Worker called as a function with fake env): `api path is proxied to /admin with secret header`; `incoming cookies and access headers are stripped`; `request without cf-access jwt header gets 403`; `non-api path is served from assets`; `response never contains the secret`; `unknown method returns 405`; `upstream 5xx is passed through with no-store`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the Worker and config; document in `docs/admin-setup.md`: create Worker `spotme-admin` via Workers Builds (root `web`, build `npm ci && npm run build`, deploy `npx wrangler deploy -c wrangler.admin.jsonc`), set secret, then Zero Trust → Access → Applications → Self-hosted → the Worker's `workers.dev` hostname → policy "allow email = owner" with one-time PIN.
- [ ] **Step 4: Run** web lint, tests, build → pass.
- [ ] **Step 5: Commit** `web: admin worker proxy with access guard`.

### Task 24: Admin UI

**Files:**
- Create: `web/app/admin/page.tsx`, `web/lib/adminApi.ts`, `web/components/admin/{EventForm,EventList,EventCard,ImportProgress}.tsx` (+ CSS modules), `web/tests/admin.test.tsx`
- Modify: `web/tests` setup if needed; reuse `ShareDialog` (Task 16) and theme (Task 15)

**Interfaces:**
- Consumes: Worker proxy paths `/api/events`, `/api/events/<slug>`, `/api/events/<slug>/sync|extend` (mirrors Task 20 routes; the UI never sees the secret).
- Produces: `adminApi`: `listEvents()`, `createEvent({name, driveUrl, expiresInDays})`, `syncEvent(slug)`, `extendEvent(slug, days)`, `deleteEvent(slug)`, each throwing `AdminApiError(code)`; page `/admin` (noindex meta): form with name, Drive link, "expires in N days" (default 30), submit button creates the event then immediately calls `syncEvent`; list of events with name, photo count, expiry date ("expires in 12 days"/"ended"), import progress bar (`role="progressbar"`, "Imported 120 of 340", failed/skipped counts) polling every 3 s only while a job is `queued|running`; per event: Share (QR, `eventUrl`), Sync again, Extend (+7/+30), Delete (confirm dialog naming the event); friendly errors for `bad_drive_link`, `import_running`, folder-not-shared ("Set the folder to 'anyone with the link', then Sync again").

- [ ] **Step 1: Write failing tests**: `create form validates name and drive link`; `submitting creates the event then starts the import`; `progress bar shows imported of total and stops polling when done` (fake timers); `Sync again is disabled while an import runs`; `delete asks for confirmation naming the event`; `not-shared error shows the fix instructions`; `expired events show ended and hide Sync`; `page sets noindex`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** using the theme classes; keep every control keyboard accessible; no secrets or Drive keys in the bundle (add a test that greps the built `out/` for `ADMIN_SECRET`/`X-Admin-Secret` strings and fails if found).
- [ ] **Step 4: Run** web lint, tests, build; extend Playwright e2e with an admin flow against the fake API (admin routes enabled with a test secret and `FakeJobRunner` flag for e2e only, via env `SPOTME_E2E_ADMIN=1` honoured only when `SPOTME_ENGINE=fake`) → pass.
- [ ] **Step 5: Commit** `web: admin page for events, drive import progress, share`.

### Task 25: Production rollout and end-to-end verification (controller + owner)

**Files:** `docs/runbook.md` (final), `docs/admin-setup.md` (verified commands)

- [ ] **Step 0 (before the merge in Step 2):** apply migration 003 to the production Neon DB: from `api/`, `DATABASE_URL=<neon url from the secret store, never echoed> .venv/bin/python -m spotme.cli list` (runs `migrate()`; additive, safe for the running revision), then verify with a SELECT on `information_schema.columns` that `events` has `drive_folder_id`, `expires_at`, `ended_at` and that `import_jobs` exists. The API never migrates at boot: merging first makes every guest event page and find-me return 500.
- [ ] **Step 1:** Owner/controller: enable Drive API, create API key (restricted to Drive API), secrets `spotme-drive-api-key` and `spotme-admin-secret`, IAM, Scheduler — per `docs/admin-setup.md`, each cloud-mutating command shown to the owner first.
- [ ] **Step 2:** Merge the feature branch to `main` with owner approval; deploy workflow updates the service and both jobs; verify `gcloud run jobs describe spotme-import`.
- [ ] **Step 3:** Owner creates the `spotme-admin` Worker + Access policy; verify unauthenticated request to the admin URL is blocked, owner email code works, and `curl` to the Cloud Run `/admin/events` without the secret returns 401/404.
- [ ] **Step 4:** Spike with a small real Drive folder shared "anyone with the link": create event in admin, watch progress, open QR on a phone, selfie finds photos, ZIP works (R2 CORS rule applied).
- [ ] **Step 5:** Test expiry: create an event with `expires_in_days=1`, then set that test event's `expires_at` into the past with one SQL `UPDATE` through the Neon tool, run `gcloud run jobs execute spotme-expire`, confirm 410 and R2 prefix deleted.
- [ ] **Step 6:** Update runbook (cold start, import duration for N photos, costs beyond 10 GB), commit `docs: admin and expiry runbook`.

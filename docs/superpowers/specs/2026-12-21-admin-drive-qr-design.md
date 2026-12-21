# SpotMe: theme, QR share, admin page, Drive import, auto-expiry (design)

Status: draft for owner approval. Builds on the live revamp (Next.js static site on Cloudflare
Workers, FastAPI on Cloud Run europe-west3, Neon Postgres + pgvector, Cloudflare R2).

## Intent

The owner wants to run an event without a terminal: type an event name, paste a Google Drive
folder link, get a QR code to print or share. Guests scan the QR, take a selfie, and see only the
photos they are in. Each event deletes itself after a chosen number of days. The app should look
and feel like claude.ai (warm paper background, terracotta accent, serif headings, soft motion).

## Goals

- Share button on the event page that shows a QR code (and copy link / native share).
- `/admin` page (owner only): create event (name, Drive folder link, "expires in N days",
  default 30), watch import progress, copy/print the QR, extend or delete an event.
- Import copies every image in the Drive folder (including sub-folders) into R2 (downsized
  originals + thumbnails) and indexes the faces, as the existing CLI does.
- "Sync again" imports only new files.
- Auto-expiry: after `expires_at`, guests get a clear "this event has ended" page; a daily job
  deletes the event's R2 objects, face vectors and photo rows.
- Visual theme in the claude.ai style using open fonts and no Claude name or logo.

## Non-goals / anti-goals

- No guest PIN (owner declined); no multi-admin accounts; no self-serve signup; no Drive OAuth.
- Anti-goal: any path that lets a non-owner create events, trigger imports, or read the Drive key.
- Anti-goal: guests learning anything about other events (slug stays unguessable, as today).

## Approaches considered (owner picked A for each decision)

- Admin lock: Cloudflare Access email code (picked), vs password in the API, vs Google sign-in.
  Cloudflare Access cannot protect a single path on a `workers.dev` address, only the whole Worker.
  So the admin UI ships as a SECOND Worker (`spotme-admin`) fully behind Access; the guest Worker
  stays public. (A custom domain would allow path rules; deferred.)
- Photo storage: copy to R2 (picked) vs serve from Drive (fragile, rate limited).
- Drive access: folder shared "anyone with the link" + Drive API key (picked), vs service account.
- Import runner: Cloud Run Job running the existing image (picked) vs background thread in the
  API (starved by CPU throttling, proven in the first deploy) vs GitHub Actions.

## Architecture

```
Owner browser --Access--> spotme-admin Worker --adds X-Admin-Secret--> Cloud Run API /admin/*
                                                                      |-- starts Cloud Run Job spotme-import
Guest browser ------------> spotme Worker (static) ---------------->  Cloud Run API /events/*
Cloud Scheduler (daily) --> Cloud Run Job spotme-expire (purge)
```

- **Admin Worker**: static admin UI plus a small script that forwards `/api/*` to Cloud Run
  and attaches `X-Admin-Secret` (Worker secret). Access guarantees only the owner reaches it; the
  secret guarantees only that Worker reaches `/admin/*` on the API (constant-time compare; secret
  in Secret Manager `spotme-admin-secret`; admin routes disabled if unset).
- **API additions** (same `app.py`-style single package, new `admin` router):
  `POST /admin/events {name, drive_url, expires_in_days}`, `GET /admin/events`,
  `GET /admin/events/{slug}` (state, totals), `POST /admin/events/{slug}/sync`,
  `POST /admin/events/{slug}/extend {days}`, `DELETE /admin/events/{slug}`.
- **Schema**: `events` gains `drive_folder_id`, `expires_at`, `ended_at`; new `import_jobs`
  (event_id, state queued|running|done|failed, total, done, failed, error, started/finished).
- **Import job** (`spotme import-drive <slug>` run as Cloud Run Job `spotme-import`, 2 vCPU /
  2 GiB, timeout hours): lists the folder recursively with Drive API v3 (`files.list`,
  API key restricted to the Drive API, key in Secret Manager `spotme-drive-api-key`),
  streams each image (`alt=media`), downsizes originals to max 2560 px, writes orig+thumb to R2,
  embeds faces, inserts rows. Idempotent by Drive file id; retries with backoff on 403/429;
  per-file failures counted, never abort the batch. Progress written to `import_jobs` every N files.
- **Expiry**: guest endpoints return `410 {"error":"expired"}` after `expires_at`; web shows an
  "event ended" page. Cloud Scheduler (free tier) triggers Cloud Run Job `spotme-expire` daily:
  deletes R2 prefix `events/<slug>/`, face rows, photo rows, then marks the event ended.
- **QR**: generated in the browser (small MIT library, SVG output, no network call); dialog with
  QR, "Copy link", "Share" (Web Share API when present), "Download PNG".
- **Theme**: CSS tokens (paper `#faf9f5`-style background, terracotta accent, near-black ink),
  open serif for headings (Newsreader) and an open sans for UI (Inter), self-hosted, soft
  fade/rise transitions honouring `prefers-reduced-motion`. Same tokens for admin.

## Constraints

- Free-tier friendly: Cloud Run Jobs only bill while running; Scheduler free tier (3 jobs);
  R2 10 GB free: downsized originals keep ~2,000 photos near the cap; document the cost beyond.
- Drive limits: respect quota errors; large folders take many minutes (progress bar).
- Privacy: faces are biometric data; deletion at expiry is the retention policy; runbook states
  how to delete an event early; consent line on the selfie screen.
- Secrets only in Secret Manager / Worker secrets; nothing secret in the repo or browser.
- Existing guest flow and tests must keep working; web stays a static export.

## Phases (each reviewed task by task)

1. Theme + QR share (web only).
2. Schema + admin API + import job + deploy workflow for the job (+ Drive API enabled, key created).
3. Admin Worker + UI + Cloudflare Access policy; secret wiring.
4. Expiry: guest 410 + page, purge job, Scheduler.

## Left to the builder

Library choices (QR, Drive client), exact table/column names, Cloud Run Job flags, UI copy.

## Open risk to verify early

- Drive API key access to "anyone with link" folders behaves as documented for the owner's real
  folder (spike on the Smoke folder before phase 2 is finished).
- `workers.dev` Access toggle behaviour for a second Worker (verify in dashboard in phase 3).

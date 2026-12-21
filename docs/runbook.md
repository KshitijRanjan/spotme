# SpotMe runbook

## Face model licences

Every model file must permit commercial use; InsightFace pretrained weights are not allowed.
Verified 2026-12-21 — full table (URLs, sha256, licences, excluded files) in
`api/models/MODELS.md`.

| File | Licence |
|---|---|
| YuNet `face_detection_yunet_2023mar.onnx` (detector) | MIT |
| AuraFace v1 `glintr100.onnx` (recogniser) | Apache-2.0 |

Download/verify: `cd api && .venv/bin/python -m spotme.engine.onnx_engine`.

## R2 bucket CORS

The web app downloads originals straight from the R2 public bucket in the browser
(for "Download all"), which is a cross-origin request. The bucket needs this CORS rule
(replace the origins with the real web origin(s); keep `http://localhost:3000` only for dev):

```json
[
  {
    "AllowedOrigins": ["https://<your-web-origin>", "http://localhost:3000"],
    "AllowedMethods": ["GET", "HEAD"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["Content-Length"],
    "MaxAgeSeconds": 3600
  }
]
```

Apply it either way:

- Cloudflare dashboard: R2 -> the bucket -> Settings -> CORS policy -> Add/Edit -> paste the rule.
- S3 API / wrangler: save the rule as `cors.json` and run
  `aws s3api put-bucket-cors --bucket <bucket> --endpoint-url https://<account-id>.r2.cloudflarestorage.com --cors-configuration '{"CORSRules": <contents of cors.json>}'`
  (or `npx wrangler r2 bucket cors set <bucket> --file cors.json`).

Notes: the web code fetches originals with `mode: "cors"` and `credentials: "omit"`; the
rule therefore needs no `AllowCredentials`. Without this rule "Download all" fails for every
photo and the app shows its "couldn't download" error.

## Smoke test

`.github/workflows/smoke.yml` runs every Monday 06:00 UTC (and on demand). It waits for the deployed API
(`GET /health`, up to 6 tries 10 s apart for a cold start), posts the committed fixture selfie
(`api/tests/fixtures/faces/obama_2012.jpg`) to `/events/<slug>/find-me` and fails unless HTTP 200 with at
least one photo. GitHub emails the repo owner when a scheduled run fails.

One-time setup:

1. Create the smoke event and index the fixture portraits (same face model as production):
   `spotme create-event --random-slug "Smoke"` (prints the slug), then
   `spotme index <slug> api/tests/fixtures/faces`.
2. In GitHub: Settings -> Secrets and variables -> Actions -> Variables, add
   `SMOKE_API_URL` (e.g. `https://spotme-api-xxxx.a.run.app`, no trailing slash) and
   `SMOKE_EVENT_SLUG` (the slug from step 1).
3. Run it manually: Actions -> smoke -> Run workflow (or `gh workflow run smoke.yml`).

## End-to-end tests

`cd web && npm run e2e` seeds a synthetic event into a throwaway Postgres database, builds the web export
and runs Playwright (Chromium, fake camera) against a local API (`SPOTME_ENGINE=fake`). Needs Postgres with
pgvector at `E2E_DATABASE_URL` (default `postgresql://postgres@localhost:5432/spotme_e2e`, created if
missing) and `npx playwright install chromium` once.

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

## Admin, Drive import and expiry

One-time cloud setup, Cloud Scheduler and verification: **[docs/admin-setup.md](admin-setup.md)**. New configuration:

| Variable | Where | Meaning |
|---|---|---|
| `ADMIN_SECRET` | service, from Secret Manager `spotme-admin-secret` | shared secret for the admin API (>= 32 chars, else admin is disabled); same value as the `spotme-admin` Worker secret |
| `CLOUD_RUN_IMPORT_JOB` | service env | full name `projects/wedding-management-480322/locations/europe-west3/jobs/spotme-import`; the API starts it with args overrides; set only when both `spotme-admin-secret` and `spotme-drive-api-key` exist |
| `DRIVE_API_KEY` | Job `spotme-import`, from `spotme-drive-api-key` | Google Drive API key (restricted to the Drive API) |

Cloud Run Jobs, deployed by `deploy-api.yml` with the service image: `spotme-import` (Drive import, 6 h, no retries,
started by the API) and `spotme-expire` (`purge-expired`, run daily by Cloud Scheduler `spotme-expire-daily`). The
workflow skips the admin wiring and the Jobs, with a `::notice::`, until the two secrets exist.

## Deploy (Cloud Run)

The API ships as the Docker image `api/Dockerfile` (python:3.11.18-slim pinned by digest,
runtime deps only via `api/requirements.lock`, face weights downloaded + sha256-verified at
build time, non-root uid 10001, one uvicorn worker on `$PORT`). `.github/workflows/deploy-api.yml`
builds it, pushes `<image>:<git sha>` and `:latest`, deploys and checks `/health`. It runs on
every push to `main` touching `api/**` (or the workflow) and on demand (Actions -> deploy-api ->
Run workflow, `gh workflow run deploy-api.yml --ref main`). CI (`ci.yml` job `docker`) builds the
same image on every push/PR and smoke-tests it (fake engine `/health` 200 within 60 s, non-root
PID 1, baked weights sha256-correct, real ONNX engine ready within 90 s).

### One-time GCP setup (ALREADY DONE — listed so it can be recreated)

| Resource | Value |
|---|---|
| Project | `wedding-management-480322` (number `580878151446`) |
| Region | `europe-west3` |
| Cloud Run service | `spotme-api` (created by the first deploy) |
| Artifact Registry (Docker) | repo `spotme` in `europe-west3` -> image `europe-west3-docker.pkg.dev/wedding-management-480322/spotme/spotme-api` |
| Runtime service account | `spotme-runtime@wedding-management-480322.iam.gserviceaccount.com` — `roles/secretmanager.secretAccessor` on each secret below |
| Deployer service account | `spotme-deployer@wedding-management-480322.iam.gserviceaccount.com` — `roles/artifactregistry.writer` on repo `spotme`, `roles/run.developer` on the project, `roles/iam.serviceAccountUser` on `spotme-runtime` |
| Secret Manager (version `latest`) | `spotme-database-url` -> `DATABASE_URL`, `spotme-r2-access-key-id` -> `R2_ACCESS_KEY_ID`, `spotme-r2-secret-access-key` -> `R2_SECRET_ACCESS_KEY` |
| Enabled APIs | `run`, `artifactregistry`, `secretmanager`, `iamcredentials` |
| Database | Neon Postgres 18 (eu-central-1), pgvector 0.8.7. Migration 003 (admin/Drive/expiry columns, `import_jobs`) must be applied BEFORE the admin-drive-qr branch is merged: the API does not migrate at boot (see `docs/admin-setup.md`, Step 0) |

Plain env set by the workflow: `SPOTME_ENGINE=onnx`, `RATE_LIMIT=10/minute`, `TRUST_PROXY=1`,
`R2_ENDPOINT_URL=https://f39e02c31df4154248419de87df48e04.r2.cloudflarestorage.com` (no bucket in
the path), `R2_BUCKET=spotme-photos`, `PUBLIC_BASE_URL=https://pub-c959639333a247c48bc513a1f5d2d34a.r2.dev`,
`ALLOWED_ORIGINS` from the repo variable. Service shape: min 0 / max 3 instances, 2 GiB, 2 vCPU,
CPU boost, concurrency 4, request timeout 60 s, port 8080.

Recreate commands (owner, for reference):

```bash
P=wedding-management-480322; R=europe-west3
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com --project $P
gcloud artifacts repositories create spotme --repository-format docker --location $R --project $P
gcloud iam service-accounts create spotme-runtime --project $P
gcloud iam service-accounts create spotme-deployer --project $P
for s in spotme-database-url spotme-r2-access-key-id spotme-r2-secret-access-key; do
  gcloud secrets create $s --project $P --replication-policy automatic   # then: gcloud secrets versions add $s --data-file=-  (paste value, never commit it)
  gcloud secrets add-iam-policy-binding $s --project $P --member serviceAccount:spotme-runtime@$P.iam.gserviceaccount.com --role roles/secretmanager.secretAccessor
done
gcloud artifacts repositories add-iam-policy-binding spotme --location $R --project $P --member serviceAccount:spotme-deployer@$P.iam.gserviceaccount.com --role roles/artifactregistry.writer
gcloud projects add-iam-policy-binding $P --member serviceAccount:spotme-deployer@$P.iam.gserviceaccount.com --role roles/run.developer
gcloud iam service-accounts add-iam-policy-binding spotme-runtime@$P.iam.gserviceaccount.com --project $P --member serviceAccount:spotme-deployer@$P.iam.gserviceaccount.com --role roles/iam.serviceAccountUser
```

### Workload Identity Federation (TO DO by the owner — not yet created)

Keyless GitHub -> GCP auth: no JSON keys, no secrets in GitHub. Only workflows of
`KshitijRanjan/spotme` running on `refs/heads/main` can impersonate `spotme-deployer`.

```bash
P=wedding-management-480322; PN=580878151446
gcloud services enable sts.googleapis.com iamcredentials.googleapis.com --project $P   # sts is NOT enabled yet
gcloud iam workload-identity-pools create github \
  --project $P --location global --display-name "GitHub Actions"
gcloud iam workload-identity-pools providers create-oidc github-oidc \
  --project $P --location global --workload-identity-pool github \
  --display-name "GitHub OIDC" \
  --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
  --attribute-condition "assertion.repository=='KshitijRanjan/spotme' && assertion.ref=='refs/heads/main'"
gcloud iam service-accounts add-iam-policy-binding spotme-deployer@$P.iam.gserviceaccount.com \
  --project $P --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/$PN/locations/global/workloadIdentityPools/github/attribute.repository/KshitijRanjan/spotme"
```

### GitHub repository variables (Settings -> Secrets and variables -> Actions -> Variables)

```bash
gh variable set GCP_WORKLOAD_IDENTITY_PROVIDER --body "projects/580878151446/locations/global/workloadIdentityPools/github/providers/github-oidc"
gh variable set GCP_SERVICE_ACCOUNT --body "spotme-deployer@wedding-management-480322.iam.gserviceaccount.com"
gh variable set ALLOWED_ORIGINS --body "https://<cloudflare-pages-origin>"   # comma-separated if several; no '|'
```

The workflow fails at its first step with a clear error while any of the three is unset.

### First deploy

1. Finish the WIF setup and set the three variables above.
2. Merge `revamp` into `main` (or, once `main` has the workflow, `gh workflow run deploy-api.yml --ref main`).
3. `roles/run.developer` cannot set IAM policy, so the deployer may be unable to apply
   `--allow-unauthenticated` (gcloud prints a "Setting IAM policy failed" warning) and the
   post-deploy health check then gets 403. If so, the owner grants public invoke once and re-runs
   the workflow:
   `gcloud run services add-iam-policy-binding spotme-api --region europe-west3 --project wedding-management-480322 --member allUsers --role roles/run.invoker`
   (Alternative that needs only `run.developer`: add `--no-invoker-iam-check` to the deploy command.)
4. `curl -s -w ' %{http_code}\n' https://<service-url>/health` -> `{"status":"ok"} 200`.
5. Complete the checklist below.

Migrations are not applied by the server (it only checks pgvector >= 0.8 at startup and logs
`startup check failed: ...` at ERROR otherwise). Every `spotme` CLI command runs `db.migrate()`
first under a Postgres advisory lock (transaction-scoped, so safe through Neon's pooler and
against concurrent runs), e.g. `cd api && DATABASE_URL=... .venv/bin/spotme list` after adding a
migration — before deploying code that needs it.

### Why `--allow-unauthenticated` is acceptable

The API is called directly by browsers of anonymous guests (selfie -> photos), so it must be
public. Protection is in the app: per-client rate limit (`RATE_LIMIT`, 10/minute) on find-me,
CORS restricted to `ALLOWED_ORIGINS`, 10 MB upload cap enforced while streaming, content-type +
real-format checks, 50 MP decoded-pixel cap for selfies, unguessable event slugs, 60 s request
timeout, and max 3 instances bounding cost. The service holds no credentials a caller can reach;
it only reads event data and returns public R2 URLs.

### Post-deploy checklist

- [ ] `/health` 200 after a cold start (measure below).
- [ ] **Verify `TRUST_PROXY_HOPS`** (default 1 = rightmost `X-Forwarded-For` entry). Cloud Run's
      front end appends the real client IP, so a client-supplied XFF must NOT change the rate-limit
      key. Send 11 requests with a forged XFF from one machine; the 11th must be 429 (if the forged
      value were used as the key, each request would get its own bucket and none would be 429):
      ```bash
      URL=https://<service-url>; SLUG=<smoke-event-slug>
      for i in $(seq 1 11); do
        curl -s -o /dev/null -w "%{http_code}\n" -H "X-Forwarded-For: 203.0.113.$i" \
          -F "file=@api/tests/fixtures/faces/obama_2012.jpg;type=image/jpeg" "$URL/events/$SLUG/find-me"
      done   # expect 200 x10 then 429
      ```
      If all 11 are 200, Cloud Run put another hop after the client: set `TRUST_PROXY_HOPS=2` (add it
      to `--set-env-vars`) and repeat. Wait 60 s between attempts (the window is per minute). The
      limiter is in-memory per instance: run this when only one instance is up (Cloud Run metrics
      -> instance count), otherwise requests spread over instances can also yield all-200.
- [ ] Run the smoke workflow (`gh workflow run smoke.yml`).
- [ ] Record cold-start seconds in the table below.

### Cold start

Procedure: make sure no instance is warm (no traffic for ~15 min, or deploy a new revision), then
`time curl -s -o /dev/null -w '%{http_code}\n' --retry 10 --retry-delay 2 --retry-all-errors https://<service-url>/health`
— or read the revision's "Container startup latency" in Cloud Run metrics.

The face model loads synchronously while the app is created, before uvicorn opens the port. Cloud
Run's default TCP startup probe therefore waits for the model, with startup CPU boost (`--cpu-boost`)
active, so startup takes a few seconds and requests queue at the front end instead of getting a
loading 503. (An earlier build loaded the model in a background thread; with request-based CPU
throttling that thread was starved and `/health` answered 503 for ~2 min after start.) No custom
`--startup-probe` is needed: the default TCP probe on port 8080 is enough because the port only opens
once the model is ready. `--no-cpu-throttling` is deliberately NOT used (it bills CPU for idle time).
If the weights fail to load, the process exits non-zero (`face model failed to load` in the logs) and
Cloud Run marks the revision failed; the previous revision keeps serving. `/health` still returns
503 + `Retry-After: 5` if the database is unreachable, and the web app's warm-up call plus one
automatic retry remains the safety net.

| Date | Revision | Cold start to `/health` 200 (s) | Notes |
|---|---|---|---|
| _pending first deploy_ | | | |

Reference: on a warm Apple M4 laptop the ONNX engine is ready ~0.4-0.5 s after process start
(model load ~0.2 s); Cloud Run adds image pull/streaming (~550-650 MB image) and slower CPUs.

### Logs

```bash
gcloud run services logs read spotme-api --region europe-west3 --project wedding-management-480322 --limit 100
gcloud beta run services logs tail spotme-api --region europe-west3 --project wedding-management-480322
```

or Cloud Console -> Cloud Run -> spotme-api -> Logs. Look for `face model failed to load`,
`startup check failed`, `unhandled <Error> on ...` (class name only — request data is never logged).

### Rollback

```bash
gcloud run revisions list --service spotme-api --region europe-west3 --project wedding-management-480322
gcloud run services update-traffic spotme-api --region europe-west3 --project wedding-management-480322 --to-revisions <good-revision>=100
```

The next deploy from `main` sends 100 % traffic to the new revision again (revert the bad commit
first). `--to-latest` returns to the newest revision.

### Capacity and search notes

- **Engine lock / model size:** the ONNX engine serialises inference behind one lock and holds
  ~260 MB of weights (AuraFace 249 MB + YuNet 0.2 MB), so the image runs one uvicorn worker and
  scales with instances (max 3). Concurrency 4 lets uploads/decodes overlap while inference queues.
- **Memory:** 2 GiB per instance. Selfies are capped at 50 MP decoded (~150 MB RGB per frame) and
  downscaled to 1600 px; bulk indexing (CLI, not on Cloud Run) keeps the 100 MP cap.
- **Approximate recall:** search uses the HNSW index (approximate nearest neighbour) with
  `hnsw.iterative_scan=relaxed_order`, `ef_search=200`, `max_scan_tuples=100000` and a per-event
  filter; a genuine match can very occasionally be missed, more likely in very large events. This
  needs pgvector >= 0.8 (Neon has 0.8.7; checked at startup and in `migrate()`).
- **Model licences:** see "Face model licences" above and `api/models/MODELS.md` (YuNet MIT,
  AuraFace v1 Apache-2.0; InsightFace weights excluded).

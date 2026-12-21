# SpotMe Revamp Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild SpotMe as a multi-event selfie-to-photos app on stable, portable infrastructure with an open face model, keeping today's behaviour.

**Architecture:** A Python package `spotme` (in `api/`) holds the face engine, image intake, pgvector search, FastAPI routes and the owner CLI. A Next.js app (in `web/`) handles camera, grid and ZIP. Postgres (Neon, pgvector) stores events/photos/face vectors; Cloudflare R2 stores originals and thumbnails. The API ships as a Docker image on Cloud Run. The old Streamlit/Render/Supabase/Drive/Rekognition code stays until the new stack is verified, then is removed in the last task.

**Tech Stack:** Python 3.11, FastAPI, psycopg 3 + pgvector, ONNX Runtime, Pillow + pillow-heif, boto3 (S3 API for R2), slowapi, pytest; Next.js (App Router, TypeScript), fflate, Playwright; Docker; GitHub Actions. Pin every dependency in lockfiles at install time.

**Spec:** `docs/superpowers/specs/2026-12-21-spotme-revamp-design.md`

## Global Constraints

- Selfies are never stored; processed in memory only (no disk writes, no logging of image bytes).
- Upload types: `image/jpeg`, `image/png`, `image/webp`, `image/heic`, `image/heif`; max 10 MB (`10 * 1024 * 1024` bytes).
- Rate limit default `10/minute` per client, overridable by env `RATE_LIMIT`.
- Up to 2000 matches per search; result photo ids de-duplicated and sorted.
- Pagination: 24 photos per page.
- CORS restricted to origins in env `ALLOWED_ORIGINS` (comma-separated).
- Every search is scoped to one event; no query may return another event's photos.
- Face model weights must have a licence permitting commercial use (verify and record in `docs/runbook.md`; InsightFace pretrained weights are not allowed).
- Face engine sits behind the `FaceEngine` protocol (Task 2); no other module imports the ONNX code directly.
- No component may rely on a free tier that pauses; Postgres is Neon, bucket is R2.
- Work on branch `revamp`; old files untouched until Task 13.

## Review Focus

1. Selfie with no detectable face → HTTP 422 with `{"error": "no_face"}`, never a 500 (Task 5).
2. iPhone HEIC selfie with EXIF rotation → face still found after upright rotation (Task 3).
3. Two events share people → search in event A never returns event B photos (Task 4).
4. Zero matches → 200 with `{"photos": []}` and the web app shows a friendly "no photos found, try again" state (Tasks 5, 10).
5. First request hits a cold container whose model is still loading → API answers 503 with `Retry-After`, and the web app warm-up call plus one automatic retry hides it (Tasks 5, 9).

---

## File Structure

```
api/
  pyproject.toml            deps + pytest/ruff config
  Dockerfile
  migrations/001_init.sql   schema
  spotme/
    config.py               env-driven Settings
    db.py                   connection pool, migrate()
    engine/base.py          FaceEngine protocol, FaceEmbedding
    engine/fake.py          deterministic engine for tests
    engine/onnx_engine.py   real model
    images.py               validate + decode + orient
    repo.py                 events/photos/faces queries
    search.py               find_photos()
    storage.py              R2 client + thumbnail helper
    routes.py / main.py     FastAPI app
    cli.py                  owner CLI
  tests/
  scripts/calibrate.py
web/                        Next.js app
.github/workflows/          ci.yml, deploy-api.yml, smoke.yml
docs/runbook.md
```

---

### Task 1: API scaffold, schema, DB layer

**Files:**
- Create: `api/pyproject.toml`, `api/spotme/__init__.py`, `api/spotme/config.py`, `api/spotme/db.py`, `api/migrations/001_init.sql`, `api/tests/conftest.py`, `api/tests/test_db.py`, `.github/workflows/ci.yml`

**Interfaces:**
- Produces: `Settings` dataclass (`database_url`, `allowed_origins: list[str]`, `rate_limit: str`, `match_threshold: float`, `r2_*`, `public_base_url`) via `get_settings() -> Settings`; `db.get_pool() -> ConnectionPool`; `db.migrate(conn) -> None` (idempotent, applies `migrations/*.sql` in order).
- Schema: `events(id uuid pk, slug text unique, name text, created_at)`, `photos(id uuid pk, event_id fk, key text, thumb_key text, unique(event_id,key))`, `faces(id bigserial pk, photo_id fk, event_id fk, embedding vector(512))`, HNSW cosine index on `faces.embedding`, btree on `faces.event_id`.

- [ ] **Step 1: Failing test** `test_migrate_creates_tables_and_is_idempotent`: run `migrate` twice against `TEST_DATABASE_URL`; assert tables `events`, `photos`, `faces` exist and `extension vector` is installed; `test_unique_event_slug`: inserting the same slug twice raises `UniqueViolation`.
- [ ] **Step 2:** Run `cd api && pytest tests/test_db.py -v` → FAIL (module missing).
- [ ] **Step 3:** Implement `config.py`, `db.py`, `001_init.sql`. `conftest.py` provides a `conn` fixture that migrates into a fresh schema per test. `ci.yml` runs ruff + pytest with a `pgvector/pgvector:pg16` service and sets `TEST_DATABASE_URL`.
- [ ] **Step 4:** Run pytest → PASS.
- [ ] **Step 5:** Commit `git add api .github/workflows/ci.yml && git commit -m "api: scaffold, schema, db layer"`.

### Task 2: Face engine interface, fake engine, ONNX engine

**Files:**
- Create: `api/spotme/engine/{__init__,base,fake,onnx_engine}.py`, `api/tests/test_engine.py`

**Interfaces:**
- Produces: `FaceEmbedding(vector: np.ndarray, area: float)` (vector float32, L2-normalised, length 512); `class FaceEngine(Protocol)` with `embed_faces(image: PIL.Image.Image) -> list[FaceEmbedding]` (sorted by `area` descending, empty list if no face) and `ready: bool`; `FakeEngine(faces: dict | callable)` returning controllable embeddings; `OnnxEngine(model_dir: Path)` with `load()` setting `ready`.
- `OnnxEngine` uses a permissively licensed model (AuraFace first choice). Download is pinned by URL + sha256 into `model_dir`; the Docker image bakes it in (Task 8).

- [ ] **Step 1: Failing tests:** `test_fake_engine_sorted_by_area` (two faces → largest first); `test_embeddings_are_unit_length` (parametrised over `FakeEngine`; also over `OnnxEngine` marked `@pytest.mark.model`, skipped when model files absent); `test_onnx_same_person_closer_than_different` using two fixture crops of the same synthetic/consented face and one of another (marked `model`).
- [ ] **Step 2:** Run `pytest tests/test_engine.py -v` → FAIL.
- [ ] **Step 3:** Implement base + fake + onnx engines (detect → align → embed; `ready` false until `load()` finishes).
- [ ] **Step 4:** Run tests → PASS (model tests skipped without weights; run them once locally with weights and record the result in the PR).
- [ ] **Step 5:** Commit `api: face engine interface and onnx engine`.

### Task 3: Image intake

**Files:**
- Create: `api/spotme/images.py`, `api/tests/test_images.py`, `api/tests/fixtures/` (small jpeg, png, webp, heic with EXIF rotation 6, corrupt bytes)

**Interfaces:**
- Produces: `ALLOWED_CONTENT_TYPES: set[str]`, `MAX_BYTES = 10 * 1024 * 1024`, `class ImageError(Exception)` with `code: str` in {`bad_type`, `too_large`, `corrupt`}, and `load_image(data: bytes, content_type: str) -> PIL.Image.Image` (RGB, EXIF-transposed, max side downscaled to 1600px).

- [ ] **Step 1: Failing tests:** `test_rejects_bad_type` (`image/gif` → `ImageError.code == "bad_type"`); `test_rejects_over_10mb` (`code == "too_large"`); `test_rejects_corrupt_bytes` (`code == "corrupt"`); `test_heic_exif_rotation_applied` (fixture rotated 90° via EXIF → returned image height > width); `test_png_with_alpha_converted_to_rgb`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement with `pillow_heif.register_heif_opener()` and `ImageOps.exif_transpose`.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `api: image intake with heic and exif handling`.

### Task 4: Repository and search

**Files:**
- Create: `api/spotme/repo.py`, `api/spotme/search.py`, `api/tests/test_search.py`

**Interfaces:**
- Consumes: Task 1 schema and `conn`.
- Produces: `repo.create_event(conn, slug: str, name: str) -> UUID`; `repo.get_event(conn, slug: str) -> Event | None`; `repo.add_photo(conn, event_id, key: str, thumb_key: str, vectors: list[np.ndarray]) -> UUID | None` (returns `None` if `(event_id,key)` already indexed); `repo.delete_event(conn, slug) -> None` (cascades); `repo.list_events(conn) -> list[Event]`; `search.find_photos(conn, event_id, vector: np.ndarray, threshold: float, limit: int = 2000) -> list[PhotoRef]` where `PhotoRef(id: UUID, key: str, thumb_key: str)`, sorted by `id`, one entry per photo.

- [ ] **Step 1: Failing tests:** `test_find_returns_matching_photos_only` (three photos, query vector equal to one's face → that photo only at threshold 0.9); `test_photo_with_two_matching_faces_returned_once`; `test_results_sorted_and_limited_to_2000`; `test_search_is_scoped_to_event` (same vector in events A and B; searching A returns no B photo ids); `test_no_matches_returns_empty_list`; `test_add_photo_twice_returns_none_second_time`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement. `threshold` is cosine similarity; query uses `1 - (embedding <=> :v) >= :t` with `WHERE event_id = :e`, `SELECT DISTINCT` per photo.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `api: event/photo repository and vector search`.

### Task 5: HTTP API

**Files:**
- Create: `api/spotme/routes.py`, `api/spotme/main.py`, `api/tests/test_routes.py`

**Interfaces:**
- Consumes: Tasks 1–4. App factory `create_app(settings: Settings, engine: FaceEngine, pool) -> FastAPI`.
- Produces endpoints: `GET /health` (200 `{"status":"ok"}` only if DB `SELECT 1` works and `engine.ready`; else 503), `GET /events/{slug}` (200 `{slug, name}` or 404), `POST /events/{slug}/find-me` (multipart `file`) → 200 `{"photos":[{"id","url","thumb_url"}]}` where URLs are `public_base_url/<key>`; errors `400 {"error": "bad_type"|"too_large"|"corrupt"}`, `404`, `422 {"error":"no_face"}`, `429` rate limit, `503` + `Retry-After: 5` when `engine.ready` is false.
- Multiple faces in selfie: use `embed_faces(...)[0]` (largest).

- [ ] **Step 1: Failing tests** (TestClient, `FakeEngine`, real test DB): `test_find_me_returns_photos`; `test_no_face_returns_422_no_face`; `test_largest_face_is_used`; `test_zero_matches_returns_empty_photos_200`; `test_bad_type_400`; `test_too_large_400`; `test_unknown_event_404`; `test_engine_not_ready_returns_503_with_retry_after`; `test_health_fails_when_engine_not_ready`; `test_rate_limit_429_after_limit` (settings with `2/minute`); `test_cors_only_allowed_origin`; `test_selfie_bytes_not_written_to_disk` (patch `open`/`tempfile` to raise; request still succeeds).
- [ ] **Step 2:** Run `pytest tests/test_routes.py -v` → FAIL.
- [ ] **Step 3:** Implement. Model loads in a background thread at startup so the container answers `/health` 503 rather than hanging.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `api: find-me, event, health endpoints`.

### Task 6: Storage and owner CLI

**Files:**
- Create: `api/spotme/storage.py`, `api/spotme/cli.py`, `api/tests/test_cli.py`

**Interfaces:**
- Consumes: Tasks 2–4.
- Produces: `storage.R2Storage(settings)` with `put(key: str, data: bytes, content_type: str) -> None`, `delete_prefix(prefix: str) -> None`; `storage.make_thumbnail(image, max_side=400) -> bytes`; console script `spotme` with subcommands `create-event <slug> <name>`, `index <slug> <folder>`, `list`, `delete-event <slug>` (asks confirmation unless `--yes`). Keys: `events/<slug>/orig/<filename>` and `events/<slug>/thumb/<filename>.jpg`. Slug generator `spotme create-event --random-slug` makes an unguessable slug (≥16 url-safe chars).

- [ ] **Step 1: Failing tests** (in-memory fake storage, `FakeEngine`, test DB): `test_index_uploads_original_and_thumbnail_and_stores_faces`; `test_index_is_idempotent` (run twice → storage `put` called once per file, DB has one photo row); `test_index_photo_with_no_faces_still_listed` (stored with zero faces; not searchable; reported in summary count `no_face`); `test_index_skips_unreadable_file_and_reports_it`; `test_delete_event_removes_rows_and_storage_prefix`; `test_random_slug_is_unguessable_length`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement CLI with `argparse`; print a summary (`indexed`, `skipped`, `no_face`, `failed`). Index processes files in a thread pool of 4.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `api: r2 storage and owner cli`.

### Task 7: Model calibration

**Files:**
- Create: `api/scripts/calibrate.py`, `docs/calibration.md`
- Modify: `api/spotme/config.py` (default `match_threshold`)

**Interfaces:**
- Consumes: `OnnxEngine`, a labelled folder `calib/<person>/*.jpg` provided by the owner (consented photos of ≥10 people, ≥5 photos each).
- Produces: script prints same-person vs different-person similarity distributions and the threshold giving ≥ 95% recall at ≤ 1% false matches on the sample; writes the chosen value to `docs/calibration.md`.

- [ ] **Step 1:** Ask the owner for the labelled sample folder (blocked until provided).
- [ ] **Step 2:** Write `calibrate.py` (CLI `python scripts/calibrate.py <folder>`); add a unit test `test_threshold_selection_picks_recall_target` on synthetic score arrays.
- [ ] **Step 3:** Run script on the sample; record numbers and chosen threshold in `docs/calibration.md`; update the default in `config.py`.
- [ ] **Step 4:** Run `pytest -q` → PASS.
- [ ] **Step 5:** Commit `api: calibrate match threshold`.

### Task 8: Docker image and Cloud Run deploy

**Files:**
- Create: `api/Dockerfile`, `.github/workflows/deploy-api.yml`, `docs/runbook.md` (deploy section)

**Interfaces:**
- Produces: image that bakes pinned model weights, runs `uvicorn spotme.main:app` on `$PORT`, non-root. Deploy workflow on push to `main` touching `api/**`: build, push to Artifact Registry, `gcloud run deploy` with `min-instances=0`, `cpu-boost`, secrets from Secret Manager (`DATABASE_URL`, R2 keys), env `ALLOWED_ORIGINS`.

- [ ] **Step 1:** Add CI step that builds the image and runs a container smoke test: start container with `FakeEngine` env flag `SPOTME_ENGINE=fake`, poll `/health` until 200 within 60 s.
- [ ] **Step 2:** Run `docker build` + smoke locally → expect `/health` 200.
- [ ] **Step 3:** Write Dockerfile and deploy workflow; document one-time GCP setup (project, Artifact Registry, Workload Identity, secrets) in runbook.
- [ ] **Step 4:** Deploy once manually; verify `curl https://<service>/health` → 200 after cold start; record cold-start seconds in runbook.
- [ ] **Step 5:** Commit `api: dockerfile and cloud run deploy`.

### Task 9: Web scaffold, event page, camera, warm-up

**Files:**
- Create: `web/` (Next.js App Router, TypeScript), `web/app/e/[slug]/page.tsx`, `web/lib/api.ts`, `web/components/Camera.tsx`, `web/tests/api.test.ts`

**Interfaces:**
- Produces: `api.getEvent(slug) -> {slug,name} | null`; `api.warmUp() -> Promise<void>` (calls `/health`, ignores failure); `api.findMe(slug, blob) -> Promise<Photo[]>` where `Photo = {id:string,url:string,thumb_url:string}`; on 503 it waits `Retry-After` seconds and retries once; throws `ApiError(code)` with codes `no_face|bad_type|too_large|corrupt|rate_limited|unavailable`. `<Camera onCapture(blob: Blob)>` uses `getUserMedia({video:{facingMode:"user"}})`, mirrors preview, captures JPEG, has a file-upload fallback when camera permission is denied.

- [ ] **Step 1: Failing tests (vitest):** `findMe retries once after 503 with Retry-After`; `findMe maps 422 no_face to ApiError("no_face")`; `warmUp swallows network errors`.
- [ ] **Step 2:** Run `cd web && npm test` → FAIL.
- [ ] **Step 3:** Implement; event page calls `warmUp()` on mount, shows event name, shows 404 page for unknown slug; privacy note "Your selfie is processed instantly and never stored".
- [ ] **Step 4:** Run tests → PASS; run `npm run build` → success.
- [ ] **Step 5:** Commit `web: scaffold, camera, api client`.

### Task 10: Results grid, pagination, retake, empty/error states

**Files:**
- Create: `web/components/ResultsGrid.tsx`, `web/components/states.tsx`, `web/tests/grid.test.tsx`
- Modify: `web/app/e/[slug]/page.tsx`

**Interfaces:**
- Consumes: `api.findMe`, `Photo`.
- Produces: `paginate<T>(items: T[], page: number, size = 24) -> {items: T[], pages: number}`; `<ResultsGrid photos onRetake>` with Prev/Next, lightbox on tap; friendly states: scanning (progress text), `no_face` ("we couldn't see a face — retake"), zero matches ("no photos found, try another selfie"), rate-limited, unavailable.

- [ ] **Step 1: Failing tests:** `paginate returns 24 per page and correct page count for 50 items (3 pages)`; `paginate clamps out-of-range page`; `ResultsGrid shows empty-state message for zero photos`; `retake button clears selfie and results`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; thumbnails use `thumb_url` with `loading="lazy"`.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `web: results grid, pagination, states`.

### Task 11: Download-all ZIP

**Files:**
- Create: `web/lib/zip.ts`, `web/components/DownloadAll.tsx`, `web/tests/zip.test.ts`
- Modify: `docs/runbook.md` (R2 CORS rule allowing GET from the web origin)

**Interfaces:**
- Produces: `buildZip(photos: Photo[], onProgress: (done: number, total: number) => void, fetchFn = fetch) -> Promise<Blob>` using fflate; files named `<n>-<id>.jpg` (unique); skips failed fetches and returns count in `buildZip.failed` result field `{blob, failed: number}`.

- [ ] **Step 1: Failing tests:** `buildZip reports progress once per photo`; `buildZip continues when one fetch fails and reports failed=1`; `zip contains one entry per successful photo with unique names`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; `DownloadAll` shows a progress bar and triggers a browser download of `spotme-photos.zip`; disabled while building; no duplicate buttons.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `web: client-side zip download`.

### Task 12: End-to-end test, PWA, weekly smoke

**Files:**
- Create: `web/public/manifest.webmanifest`, `web/e2e/find-me.spec.ts`, `web/playwright.config.ts`, `.github/workflows/smoke.yml`, `api/scripts/seed_test_event.py`
- Modify: `.github/workflows/ci.yml`

**Interfaces:**
- Produces: Playwright test using Chromium fake-camera flags against a local API running with `SPOTME_ENGINE=fake` and a seeded event; `smoke.yml` runs weekly (`cron: "0 6 * * 1"`) and on demand, calling the **deployed** API: `POST /events/<smoke-slug>/find-me` with a stored known selfie (repo secret/test asset of a consenting person, or a synthetic face) and asserting ≥ 1 photo returned; failure notifies via GitHub.

- [ ] **Step 1: Failing test:** `e2e: selfie → grid shows N thumbnails → pagination → download button enabled`.
- [ ] **Step 2:** Run `npx playwright test` → FAIL.
- [ ] **Step 3:** Implement seeding script, manifest + icons, CI e2e job, weekly smoke workflow.
- [ ] **Step 4:** Run e2e → PASS; trigger `smoke.yml` manually against production → green.
- [ ] **Step 5:** Commit `e2e, pwa manifest, weekly smoke test`.

### Task 13: Cutover, docs, cleanup

**Files:**
- Modify: `README.md`, `CLAUDE.md` (rewrite for new stack; remove "app.py is the sole backend file")
- Create: `docs/runbook.md` (final), `.github/dependabot.yml`
- Delete (only after owner confirms new stack works end to end): `app.py`, `frontend.py`, `Dockerfile` (root), `requirements.txt`, `scripts/`, `tests/`, `.github/workflows/keepalive.yml`

**Interfaces:**
- Produces: runbook covering env vars, deploy, R2 CORS, how to add an event (`spotme create-event --random-slug`, `spotme index`), what to do if a vendor changes terms, model licence note.

- [ ] **Step 1:** Create one real event with the CLI, index real photos, open the web link on a phone, run the flow and a download. Report results to the owner.
- [ ] **Step 2:** Ask owner to confirm cutover; **do not delete old files until they say yes.**
- [ ] **Step 3:** Delete old files, rewrite docs, add Dependabot for pip, npm, GitHub Actions.
- [ ] **Step 4:** Run full CI (`pytest`, `npm test`, e2e) → all green.
- [ ] **Step 5:** Commit `retire old stack, docs, dependabot`.

### Task 14 (optional): Re-index the old wedding

- [ ] Download originals from Drive to a local folder, run `spotme create-event --random-slug "<name>"` then `spotme index <slug> <folder>`; verify with a selfie; then shut down Render, Supabase, HF Space and delete AWS Rekognition collection (owner performs account-side deletions).

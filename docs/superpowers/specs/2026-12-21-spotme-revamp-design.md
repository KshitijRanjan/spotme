# SpotMe revamp — design

Status: draft for approval. Date: 2026-12-21.

## Intent and why

SpotMe lets event guests take a selfie and get every photo they appear in. Logic stays the same; the platform is rebuilt so it stops needing "revival".

Why it keeps breaking today: five separate free/trial tiers chained together (Streamlit on HF Spaces, FastAPI on Render, AWS Rekognition, Supabase, Google Drive). Rekognition's free tier has now expired; Supabase pauses idle projects; Render sleeps; Drive thumbnail links are unofficial.

Goal now: one gallery per event, reusable for many events, operated only by the owner via a CLI.

## Goals

- Same behaviour: selfie in, matching photos out, paginated grid (24/page), download-all ZIP.
- Selfie never stored; processed in memory only.
- Near-zero running cost; free tiers acceptable but no component may silently pause or expire.
- Many events: each event is isolated, has its own shareable link.
- Portable parts: container, Postgres, S3-compatible bucket. Any one can be moved to another host without app rewrites.
- Face engine behind a small interface so it can be swapped (open model default, Rekognition as optional fallback).

## Non-goals

- No self-serve signup, accounts, or admin web UI (owner uses a CLI).
- No billing, no multi-tenant isolation beyond per-event separation.
- No native mobile apps (mobile-first web/PWA only).
- No migration of the old wedding's data is required to ship (optional later step: re-index it through the new CLI).

## Anti-goals (failure even if it works)

- Depending on any service whose free tier can lapse without a way to pay a few dollars to keep it.
- Using face-model weights whose licence forbids commercial use (e.g. InsightFace pretrained weights) — keeps the product option open.
- Storing selfies or exposing one event's photos via another event's link.

## Approaches considered

1. **Next.js web app + Python API container + Postgres/pgvector + R2** — chosen.
2. All-TypeScript on Cloudflare with in-browser face embeddings: fewest vendors, but weaker phone-side accuracy and heavy first load.
3. Vercel monolith + rented GPU inference: simple deploy, but adds a paid vendor and per-use bill.

Also weighed for the face engine: paid Rekognition (a few dollars/event, no ops), browser-side embedding, dlib (weaker accuracy), other paid APIs (gated or unclear terms). Chosen: open model with a permissive licence (AuraFace or equivalent; verify licence and accuracy during implementation) plus pgvector, with an engine interface so Rekognition can be plugged back in.

## Architecture (chosen)

| Job | Component | Notes |
|---|---|---|
| Website | Next.js (mobile-first, PWA) on Cloudflare Pages | Camera capture, grid, pagination, ZIP download |
| API | Python (FastAPI) in a Docker container on Google Cloud Run | Scale to zero; model loaded at start; warm-up call when camera opens to hide cold start |
| Face matcher | Open face model via ONNX Runtime, inside the API container | Embedding + similarity threshold (equivalent of old threshold 70, to be calibrated) |
| Memory | Neon Postgres with pgvector | `events`, `photos`, `faces` (embedding vector, photo_id, event_id) |
| Photos | Cloudflare R2 (S3 API) | Originals + generated thumbnails; served via public bucket/CDN URLs |
| Admin | Python CLI | `create-event`, `index <event> <folder>`, `list`, `delete-event`; reuses the API's face code |

Flow: guest opens `/e/<event-slug>` → camera → selfie POST to `/events/<slug>/find-me` → API embeds the face(s) in the selfie, queries pgvector filtered by event, returns de-duplicated photo URLs → grid with thumbnails → ZIP built from R2 originals.

## Behaviour preserved from today

- Accepted upload types jpeg/png/webp/heic/heif; 10 MB limit; rate limit (default 10/min per client).
- Return de-duplicated, sorted photo list; up to 2000 matches; empty result handled gracefully.
- Pagination 24 per page; "Try again" retake flow; progress shown while zipping.
- CORS restricted to the deployed frontend origin.

## Durability measures (what stops the "recovery" cycle)

- Pinned dependency versions, lockfiles, Dependabot.
- Infrastructure described in the repo (Dockerfile, deploy workflow, `.env.example`, short runbook).
- Weekly scheduled CI smoke test: search with a known selfie against a small test event; fails loudly by email/GitHub notification.
- Health endpoint that exercises DB + model.
- Neon wakes automatically on connection (unlike Supabase pause); documented fallback hosts if any vendor changes terms.

## Constraints

- Cloud Run needs a card on file (owner confirmed OK); expected usage within free tier.
- Neon and R2 free-tier limits apply; storage per event depends on photo count and size (original + thumbnail).
- HEIC decoding needs library support in the API container.

## Left to the builder (calls to settle in the plan)

- Exact model (AuraFace vs alternative), embedding size, match-threshold calibration against a labelled sample.
- Multiple faces in a selfie: default to the largest face; reject if none detected (behaviour to confirm).
- Thumbnail generation location (CLI at index time — proposed).
- Event link privacy: unguessable slug (proposed), no password in v1.
- Test strategy: carry over and adapt existing tests; add model-engine contract tests.
- Staged cutover: build new alongside old; retire old services only after verification.

## Size and order of work

Project-sized. Proposed order: (1) data model + CLI indexing + face engine, (2) API, (3) web app, (4) deploy + CI smoke test + runbook, (5) optional re-index of the old wedding.

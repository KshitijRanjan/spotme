# Admin, Drive import and expiry: one-time setup

Everything here is a one-time cloud setup for the admin API, the Google Drive import Job and the daily expiry Job.
Each step is marked **Owner** (needs your Google/Cloudflare login or console) or **Controller (Claude, with owner's OK)**
(commands Claude may run for you once you say yes). Never paste a key or secret into chat, a commit or an issue.

> **Order matters.** The `deploy-api` workflow runs on every merge to `main`. It checks whether the secrets
> `spotme-admin-secret` and `spotme-drive-api-key` exist and only then wires them in:
> - no `spotme-admin-secret`: the service is deployed as before, without `ADMIN_SECRET`
>   (admin stays disabled) and a `::notice::` is printed;
> - no `spotme-drive-api-key`: the Jobs `spotme-import` and `spotme-expire` are not deployed, with a `::notice::`;
> - `CLOUD_RUN_IMPORT_JOB` is set on the service only when BOTH secrets exist (the import Job needs the Drive key);
> - a check that fails for any reason other than not-found / permission-denied fails the workflow (no silent skip).
>
> **Step 0 (before anything is merged to `main`): apply database migration 003 to the production Neon database.**
> The API never migrates at boot, and the new code selects the columns `drive_folder_id`, `expires_at`, `ended_at`
> on every event read. If `main` deploys before the migration, every guest event page and find-me answers 500.
> The migration is additive (`ADD COLUMN IF NOT EXISTS`, a new table and a partial index) and safe for the revision
> that is running now, so applying it early breaks nothing. From `api/`, with the Neon connection string supplied from
> your secret store (never echo or paste it):
>
> ```bash
> DATABASE_URL="$(<read it from your secret store>)" .venv/bin/python -m spotme.cli list   # `list` runs migrate()
> # then check, with the same connection string:
> #   SELECT column_name FROM information_schema.columns WHERE table_name = 'events'
> #     AND column_name IN ('drive_folder_id','expires_at','ended_at');   -- expect 3 rows
> #   SELECT to_regclass('import_jobs');                                  -- expect import_jobs
> ```
>
> Then create the secrets (steps 2-3) and the IAM bindings (step 4) **before** the deploy in step 5. Until the merge,
> production keeps running the old revision unchanged (the migration is additive). The workflow's own check runs as `spotme-deployer`, which needs metadata read access to the secrets
> (step 4a); without it the workflow reads "not set up yet" even when the secret exists.

```bash
P=wedding-management-480322; R=europe-west3
RUNTIME=spotme-runtime@$P.iam.gserviceaccount.com
DEPLOYER=spotme-deployer@$P.iam.gserviceaccount.com
```

## 1. Enable APIs (Controller, with owner's OK)

`run`, `secretmanager`, `artifactregistry`, `iamcredentials` are already enabled. Add Drive and Scheduler:

```bash
gcloud services enable drive.googleapis.com cloudscheduler.googleapis.com --project $P
gcloud services list --enabled --project $P | grep -E 'run|drive|cloudscheduler'   # check run.googleapis.com too
```

## 2. Drive API key (Owner)

1. Cloud console -> APIs & Services -> Credentials -> **Create credentials -> API key**.
2. Open the new key -> **API restrictions -> Restrict key -> Google Drive API** -> Save. (Leave application restrictions
   as none: Cloud Run egress IPs are not fixed.)
3. Store it without echoing it. The prompt reads the key silently; it never lands in shell history:

```bash
gcloud secrets create spotme-drive-api-key --project $P --replication-policy=automatic
printf 'Drive API key: '; read -rs KEY; echo      # works in bash and zsh; input is not echoed
[ -n "$KEY" ] && printf '%s' "$KEY" | gcloud secrets versions add spotme-drive-api-key --project $P --data-file=- \
  || echo "empty key, nothing stored" >&2
unset KEY
```

The Drive folder to import must be shared "Anyone with the link" (the key only reads public files).

## 3. Admin secret (Owner)

Generate it directly into Secret Manager so it is never displayed (the app needs at least 32 characters; this is 64):

```bash
openssl rand -hex 32 | tr -d '\n' | gcloud secrets create spotme-admin-secret --project $P \
  --data-file=- --replication-policy=automatic
```

The **same value** must later be set as the `ADMIN_SECRET` secret of the `spotme-admin` Worker: that is done in
part 9b, after the Worker exists (it is created in 9a). Do not run `wrangler secret put` before then.

## 4. IAM (Owner, or Controller with owner's OK)

`spotme-deployer` already has `roles/run.developer` (enough to deploy Jobs) and `roles/iam.serviceAccountUser` on
`spotme-runtime`. Add only what is missing:

```bash
# a) deployer may check that the secrets exist (metadata only, cannot read values)
for s in spotme-admin-secret spotme-drive-api-key; do
  gcloud secrets add-iam-policy-binding $s --project $P --member serviceAccount:$DEPLOYER --role roles/secretmanager.viewer
  # b) runtime may read them
  gcloud secrets add-iam-policy-binding $s --project $P --member serviceAccount:$RUNTIME --role roles/secretmanager.secretAccessor
done
```

c) Let the API start the import Job with argument overrides. The Job must exist first, so run this **after the first
deploy in step 5**:

```bash
gcloud run jobs add-iam-policy-binding spotme-import --project $P --region $R \
  --member serviceAccount:$RUNTIME --role roles/run.jobsExecutorWithOverrides
```

## 5. First deploy (Controller, with owner's OK)

After steps 2-4a/4b, run the workflow (or merge to `main`):

```bash
gh workflow run deploy-api.yml --ref main
```

It deploys the service with `ADMIN_SECRET` (and `CLOUD_RUN_IMPORT_JOB` when the Drive key secret also exists), then
creates/updates the Jobs. Now do step 4c.

Jobs, for reference. Both use the same image tag as the service and `spotme-runtime`. The image has no `spotme`
console script, so the Jobs run the CLI as `python -m spotme.cli` (`--command`); per-execution **overrides replace
`args` only**, which is how the API runs `import-drive <slug> --job-id <id>`.

| Job | Resources | Timeout / retries | Command + default args | Env / secrets |
|---|---|---|---|---|
| `spotme-import` | 2 vCPU, 2 GiB | 6 h, 0 retries | `python -m spotme.cli`, `--help` (real args come from the API) | `SPOTME_ENGINE=onnx`, R2 + `PUBLIC_BASE_URL`; `DATABASE_URL`, R2 key pair, `DRIVE_API_KEY` |
| `spotme-expire` | 1 vCPU, 1 GiB | 30 min, 1 retry | `python -m spotme.cli`, `purge-expired` | R2 + `PUBLIC_BASE_URL`; `DATABASE_URL`, R2 key pair (no face model, no Drive key) |

## 6. Cloud Scheduler for expiry (Controller, with owner's OK)

```bash
gcloud iam service-accounts create spotme-scheduler --project $P --display-name "SpotMe scheduler"
gcloud run jobs add-iam-policy-binding spotme-expire --project $P --region $R \
  --member serviceAccount:spotme-scheduler@$P.iam.gserviceaccount.com --role roles/run.invoker

gcloud scheduler jobs create http spotme-expire-daily --project $P --location $R \
  --schedule "0 3 * * *" --time-zone "Asia/Kolkata" \
  --uri "https://run.googleapis.com/v2/projects/$P/locations/$R/jobs/spotme-expire:run" \
  --http-method POST \
  --oauth-service-account-email spotme-scheduler@$P.iam.gserviceaccount.com
```

OAuth (not OIDC) is correct for `*.googleapis.com` endpoints. The schedule is 03:00 India time daily.

## 7. Verify (Controller, with owner's OK)

```bash
gcloud run jobs describe spotme-import --project $P --region $R
gcloud run jobs describe spotme-expire --project $P --region $R
# WARNING: this performs a REAL purge of expired events in production, now.
gcloud run jobs execute spotme-expire --project $P --region $R --wait
gcloud scheduler jobs run spotme-expire-daily --project $P --location $R   # trigger the schedule now
gcloud run jobs executions list --project $P --region $R --job spotme-expire
```

Disable / roll back: `gcloud scheduler jobs pause spotme-expire-daily --project $P --location $R` (resume with
`resume`). To switch the admin API off quickly: `gcloud run services update spotme-api --project $P --region $R --remove-secrets ADMIN_SECRET`
(the next deploy re-adds it while `spotme-admin-secret` exists; delete the secret entirely to keep it off. Disabling its version is NOT a kill switch: a disabled latest version still passes the existence check, so the deploy wires it and the revision fails to start. Revoking the deployer's viewer binding is not one either: it only lands in the workflow's permission-denied warning branch).

## 8. Cost

Cloud Run Jobs bill only while an execution runs (an import is a few CPU-hours at most, expiry a minute a day).
Cloud Scheduler's free tier covers 3 jobs; this uses 1. Secret Manager: a few cents at most. R2 free tier is 10 GB of
storage; the expiry Job exists to keep event photos inside it.

## 9. Admin site (Worker + Access) (Owner, dashboard steps; Controller may run the wrangler commands with owner's OK)

The admin UI and its `/api/*` proxy run as a **second** Worker, `spotme-admin` (config `web/wrangler.admin.jsonc`,
code `web/worker/admin-worker.ts`). Cloudflare Access can protect a whole `workers.dev` hostname but not a single path
on it, which is why admin is a separate Worker rather than `/admin` on the public guest Worker `spotme`.

What the Worker does: static files from the same `web/out` export; `/api/events`, `/api/events/<slug>`,
`/api/events/<slug>/sync|extend` are forwarded to Cloud Run `/admin/...` with `X-Admin-Secret` added. Every `/api`
request must carry a valid Access token (`Cf-Access-Jwt-Assertion`, signature checked against the team's keys);
otherwise 403. While `ACCESS_TEAM_DOMAIN`, `ACCESS_AUD`, `ADMIN_SECRET` or `API_BASE` is empty, every `/api` request
answers 503 `admin_not_configured`, so the Worker is safe to deploy before Access exists.

Wrangler is **not** a project dependency. Its version is pinned in the command text: `4.176.2` in
`web/package.json` (`deploy:admin`) and in the commands below. To upgrade, change it in all three places
(this doc, `package.json`, the comment in `wrangler.admin.jsonc`) and in the Workers Builds deploy command.

### 9a. Create the Worker (Owner)

1. Cloudflare dashboard -> **Workers & Pages -> Create -> Import a repository** -> the same GitHub repo as `spotme`.
2. **Project name: `spotme-admin`** (must equal `name` in `wrangler.admin.jsonc`, or the build fails).
3. Build settings:
   - Root directory: `web`
   - Build command: `npm ci && npm run build`
   - Deploy command: `npx --yes wrangler@4.176.2 deploy -c wrangler.admin.jsonc`
   - Production branch: `main` (the Worker exists once this branch is merged and built).
4. Let the first build run. The admin page is reachable on `https://spotme-admin.<subdomain>.workers.dev` but `/api`
   answers 503 until 9b and 9c are done. The static files contain no secret.

### 9b. Set the secret (Owner, or Controller with owner's OK)

From `web/` (the piped command from part 3; nothing is printed or stored in history):

```bash
gcloud secrets versions access latest --secret spotme-admin-secret --project wedding-management-480322 \
  | npx --yes wrangler@4.176.2 secret put ADMIN_SECRET -c wrangler.admin.jsonc
npx --yes wrangler@4.176.2 secret list -c wrangler.admin.jsonc     # shows the name ADMIN_SECRET only, never the value
npx --yes wrangler@4.176.2 secret list                            # guest Worker `spotme`: ADMIN_SECRET must NOT be listed
```

### 9c. Cloudflare Access (Owner)

1. **Zero Trust -> Access -> Applications -> Add an application -> Self-hosted**.
2. Application domain: the Worker's hostname `spotme-admin.<subdomain>.workers.dev` (whole hostname, no path).
   (Alternative with the same effect: Worker -> **Settings -> Domains & Routes -> workers.dev -> Enable Cloudflare
   Access**, then **Manage Cloudflare Access** to edit the policy as in step 3.)
3. Policy: action **Allow**, **Include -> Emails -> `<owner-email>`**. Nothing else (no "Everyone", no email domain).
4. Identity providers: **One-time PIN** only.
5. Save, then open the application and copy:
   - **Application Audience (AUD) tag** -> `vars.ACCESS_AUD` in `web/wrangler.admin.jsonc`;
   - the team domain `<team>.cloudflareaccess.com` (shown under Zero Trust -> Settings as the team domain) ->
     `vars.ACCESS_TEAM_DOMAIN` (host only; a pasted `https://` and trailing `/` are tolerated).
   Neither value is a secret; both are committed.
6. Commit on a branch, merge to `main` with owner approval; Workers Builds redeploys. Preview URLs are disabled in the
   config (`preview_urls: false`) so the protected `workers.dev` hostname is the only way in.

### 9d. Verify (Owner, or Controller with owner's OK)

- [ ] A private/incognito browser opening `https://spotme-admin.<subdomain>.workers.dev/admin` gets the Access login
      (email PIN), never the page. Only `<owner-email>` receives a PIN that works.
- [ ] `curl -i https://spotme-admin.<subdomain>.workers.dev/api/events` (no token) -> a redirect to
      `<team>.cloudflareaccess.com` or 403; never event data.
- [ ] `curl -i -H 'Cf-Access-Jwt-Assertion: x' https://spotme-admin.<subdomain>.workers.dev/api/events` -> never data.
- [ ] Signed in as the owner, the admin page lists events (the Worker forwarded with the secret).
- [ ] Direct Cloud Run without the secret: `curl -i https://spotme-api-otuslmqeuq-ey.a.run.app/admin/events` -> 401/404.
- [ ] The guest Worker (`spotme`) answers 404/asset for `/api/events` and has no `ADMIN_SECRET` (9b last command).
- [ ] Browser devtools on the admin page: no `X-Admin-Secret` in any request or response (the Worker adds it on the
      server side only); `npm test` also checks that `web/out` never contains that string.

Roll back / lock out quickly: Worker -> Settings -> Domains & Routes -> disable `workers.dev`, or
`npx --yes wrangler@4.176.2 secret delete ADMIN_SECRET -c wrangler.admin.jsonc` (then `/api` answers 503).

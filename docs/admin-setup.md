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
> So create the secrets (steps 2-3) and the IAM bindings (step 4) **before** the deploy in step 5. Production keeps working
> in the meantime. The workflow's own check runs as `spotme-deployer`, which needs metadata read access to the secrets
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

The **same value** must later be set as the `ADMIN_SECRET` secret of the `spotme-admin` Worker (Task 23 documents the
Worker side). Hand it over by piping, so it never prints and is never in shell history or the clipboard
(run from the Worker's directory):

```bash
gcloud secrets versions access latest --secret spotme-admin-secret --project wedding-management-480322 | npx wrangler secret put ADMIN_SECRET
```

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

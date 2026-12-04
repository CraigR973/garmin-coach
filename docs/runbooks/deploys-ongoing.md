# Ongoing Deploy Runbook

Day-to-day deploy and recovery notes for the live Phase 0b stack.

## Current Posture

Production is live and GitHub-connected:

- Backend: Railway service `api`, auto-deployed from `CraigR973/garmin-coach` branch `main`
- Frontend: Vercel project `garmin-coach`, auto-deployed from `CraigR973/garmin-coach` production branch `main`
- Frontend previews: Vercel creates PR/branch preview deployments
- Database: Supabase project `pzqmswvozjnkxbqqowuj`, schema `coach`

Manual CLI deploys are break-glass only. See Decision #39.

## Backend Deploy

For backend code or migrations, push/merge to `main`. Railway builds the repo-root Dockerfile and deploys service `api`.

Break-glass manual deploy:

```bash
railway up --service api
```

Then verify:

```bash
curl -fsS https://api-production-e2bc7.up.railway.app/api/v1/health
```

Expected:

```json
{"status":"ok"}
```

Notes:

- Source changes need `railway up`; `railway redeploy` may reuse the existing image.
- The Railway healthcheck is `/api/v1/health` with a 300 second timeout.
- The Dockerfile command runs `alembic upgrade head` before uvicorn starts.
- If startup/migrations fail, the new container never passes healthcheck and the previous deployment should keep serving.

### Railway configuration as code (Batch 287)

`.railway/railway.ts` holds Railway's settings in each service's own
configuration: the Dockerfile builder on `api`, `weekly-review` and
`trend-narratives`, and on `api` the `/api/v1/health` check (300 s),
`ON_FAILURE` × 3 and `sleepApplication: false`. It was applied on 27 Sep 2026
and `railway.toml` was removed the same day (Railway stops reading it on
1 Dec 2026). Railway reads the file **only when `railway config apply` runs**,
never during a deploy.

Three rules:

- Change a Railway setting in `.railway/railway.ts`, not in the console, then
  `railway config plan` and `railway config apply`. The file manages the whole
  project, and a whole-project apply can delete a resource it omits; the plan's
  "to destroy" count must be 0.
- Adding a variable in the Railway console? Add its name to the `api` service's
  `env` in `.railway/railway.ts` as `preserve()` in the same change. A variable the
  file omits is **deleted by the next apply** (1 Dec 2026: four were missing, so a
  plan showed 4 to destroy). Declaring one before it exists is harmless.
- Planning needs Node 22.6+ and the SDK pinned in `.railway/package.json`
  (`npm ci --prefix .railway`). See `.railway/README.md`.
- Every plan shows one change on `api` (`restartPolicyType` and
  `sleepApplication`) because Railway stores default values as unset. It is
  expected; `.railway/README.md` has the evidence that both are in effect.

## Frontend Deploy

For frontend code/config changes, push/merge to `main`. Vercel builds from the repo-root project with root `vercel.json`.

Break-glass manual deploy:

```bash
~/.local/bin/vercel --prod
```

The app uses same-origin API calls in production:

- `VITE_API_URL=""`
- frontend calls `/api/*`
- repo-root `vercel.json` rewrites `/api/*` to Railway

Do not set `VITE_API_URL` to the Railway URL unless you deliberately want direct cross-origin calls and have verified backend CORS/auth behavior.

## Migrations

Before deploying a migration:

```bash
PYTHONPATH=/Users/craigrobinson/garmin-coach/apps/api \
  /Users/craigrobinson/garmin-coach/apps/api/.venv/bin/python -m pytest
```

CI also runs an Alembic migration check:

1. `alembic upgrade head`
2. `alembic downgrade base`

Production migrations run automatically during Railway container startup. A migration that fails before uvicorn starts should fail the deployment healthcheck instead of cutting over.

Manual recovery options:

- Fix the migration and run `railway up --service api` again.
- If a migration partially succeeded and the app cannot start, inspect Supabase state before writing a corrective migration.
- Do not point Railway at transaction-mode pooler port `6543`; use session mode `5432`.

## Rollback

Railway:

- Prefer dashboard rollback to the previous successful deployment if a source deploy is bad.
- Use logs to confirm whether the failure is in Alembic startup or application boot.

Vercel:

- Promote a previous successful deployment from the Vercel dashboard if the frontend is bad.
- Re-run `~/.local/bin/vercel --prod` after fixing source/config.

Supabase:

- Treat DB rollback as a migration exercise, not a dashboard click.
- Use Alembic downgrade only after checking whether live data would be lost.

## GitHub Auto-Deploy Verification

After `CI` succeeds for a `main` merge, the `Production deploy freshness`
workflow polls both the direct Railway health URL and Vercel's same-origin
`/api/v1/health` for that exact merge SHA, or a newer commit that contains it
(Batch 400, Decision #521: a second push inside the 15 minutes used to fail the
first run, 29 of the 30 failures before 2 Dec 2026). Whether a newer commit
contains the merge is asked of GitHub's compare API with the workflow's own
read-only token. It retries for at most 15 minutes; timeout, network failure,
`sha=unknown`, a stale SHA, or a newer one GitHub does not vouch for fails the
workflow and emits a GitHub error annotation, and each path's line says which. That failing workflow is the independent alert
for the dropped-webhook incident class; it does not run inside the API scheduler.

The same bounded check can be run manually without credentials (GitHub answers
60 compare questions an hour without a token; drop `--repository` to accept
only the exact commit):

```bash
python3 scripts/monitor_deploy_freshness.py \
  --expected-sha "$(git rev-parse HEAD)" \
  --repository CraigR973/garmin-coach \
  --endpoint railway=https://api-production-e2bc7.up.railway.app/api/v1/health \
  --endpoint vercel=https://garmin-coach-one.vercel.app/api/v1/health
```

Railway:

```bash
railway status
railway service source connect --repo CraigR973/garmin-coach --branch main --service api --json
```

The second command is idempotent; it should report repo `CraigR973/garmin-coach`, branch `main`, and `disconnected: false`.

Vercel:

```bash
~/.local/bin/vercel git connect --cwd /Users/craigrobinson/garmin-coach
~/.local/bin/vercel api /v9/projects/prj_fHufaAaQq2jGuDX8nvI6LwUQOIdL --cwd /Users/craigrobinson/garmin-coach
```

Expected Vercel project fields:

- `link.type`: `github`
- `link.org`: `CraigR973`
- `link.repo`: `garmin-coach`
- `link.productionBranch`: `main`
- `gitProviderOptions.createDeployments`: `enabled`
- `nodeVersion`: `20.x`

With the current single-backend posture, Vercel preview deploys proxy to the production Railway API and production database. Preview is fine for visual review; avoid mutating production data from previews.

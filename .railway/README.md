# Railway configuration as code

`railway.ts` in this folder is garmin-coach's Railway configuration: the `api`
service and the `api-volume`
backups volume. It was imported with `railway config pull` on 26 Sep 2026 and
then edited (Batch 287, Decision #355).

**Railway does not read this folder during deploys.** It takes effect only when
someone runs `railway config apply`. It was applied on 27 Sep 2026 and
`railway.toml` was removed the same day, so the settings below now live in each
service's own configuration and nothing in the repository overrides them.

**Batch 371, 6 Nov:** both retired cron services were deleted through exact service IDs, not a whole-project apply. The fresh plan named only those two deletions plus Railway's known API-default drift; direct deletions avoided touching API defaults or redeploying it. Full API/volume configuration compared equal before/after. Weekly-review and trend-narratives stay in the API scheduler. The four approved backup settings are declared as `preserve()`; do not apply this file until their console values exist.

## What it states

- The API builds the repo-root `Dockerfile` (`DOCKERFILE` builder). The
  Dockerfile's `CMD` runs `alembic upgrade head` before uvicorn, and pinning
  the builder stops Railway detecting the monorepo root as a Node project.
- `api`: health check `/api/v1/health` with a 300 s timeout, restart policy
  `ON_FAILURE` with 3 retries, `sleepApplication: false` (the API runs the
  in-process scheduler), the `/data/backups` volume mount and its Railway domain.
- No standalone `weekly-review` or `trend-narratives` resource. Do not recreate them.
- Every variable is `preserve()`: the value stays in Railway and none is in git.
  A variable set in the console and missing here is deleted by the next apply, so
  add its `preserve()` line when the variable is added (Decision #515).

## Before you plan or apply

- Node 22.6 or newer (the CLI runs this file with `--experimental-strip-types`).
- The SDK, pinned in `package.json` / `package-lock.json` here:
  `npm ci --prefix .railway`, from the repository root.

## Commands (from the repository root)

```bash
railway config plan --detailed-exit-code --verbose
```

```bash
railway config apply
```

`plan` changes nothing. `apply` shows the same plan and asks before changing
anything.

## One rule to keep

This file manages the whole project, and Railway's own guidance is that a
whole-project apply **can delete a resource the file omits**. Add a new service
or volume to this file before (or instead of) creating it in the Railway
console, and read the plan's "to destroy" count before every apply — it must be
0 unless you mean to delete something.

## Two things that look wrong and are not (found at the apply, 27 Sep 2026)

- **Every plan shows one change on `api`**: `deploy.restartPolicyType`
  (null → "ON_FAILURE") and `deploy.sleepApplication` (null → false). Railway
  stores a setting equal to its default as unset, and the plan compares the
  file's explicit value with that. Both are what runs: the API's deployment
  manifest reads `ON_FAILURE` with 3 retries and `sleepApplication: false`.
  Applying again changes nothing. The file keeps both stated because the API
  must never sleep (it runs the in-process scheduler), and before this apply its
  deployments ran with sleeping **on**.
- **The API's `serviceInstance` query still reports `builder: RAILPACK`.** That
  field is a legacy view. The environment's own config (`environment.config`),
  which deployments are built from, says `DOCKERFILE` for all three services,
  and every deployment's manifest confirms it.

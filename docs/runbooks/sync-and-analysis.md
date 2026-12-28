# Sync and Analysis Runbook

Day-to-day observability and recovery for the scheduled sync and analysis jobs.

## Log format

The backend emits structured JSON logs via structlog. Every log line is a JSON object:

```json
{"event": "garmin activity poll complete", "profiles": 1, "activities": 3, "analyses_generated": 1, "timestamp": "2026-06-20T07:01:00Z", "level": "info"}
```

Key fields:

- `event` — the log message (see per-job events below)
- `level` — `info`, `warning`, or `error`
- `correlation_id` — request-scoped, auto-generated
- `timestamp` — ISO-8601 UTC
- Exception payloads appear as `exception` with traceback

On Railway, view logs via the Railway dashboard → service `api` → **Deployments → Logs**, or stream with:

```bash
railway logs --service api --tail
```

## Scheduler jobs summary

| Job ID | Trigger | Success event | Failure event |
|---|---|---|---|
| `daily_backup` | 03:00 UTC daily | `scheduled backup complete` | `scheduled backup failed` |
| `hive_temperature_poll` | every 15 min | `hive temperature poll complete` | `hive temperature poll failed` |
| `morning_weather_sync` | 06:30 Europe/London | `morning weather sync complete` | `morning weather sync failed` |
| `garmin_activity_poll` | every 60 min | `garmin activity poll complete` | `garmin activity poll failed` |
| `evening_sleep_nudge` | 20:00 Europe/London | `evening sleep nudge complete` | `evening sleep nudge failed` |
| `evening_monitoring_alerts` | 19–22:00 every 15 min (Europe/London) | `evening monitoring alerts complete` | `evening monitoring alerts failed` |

All job failures are swallowed at the top level (the log event includes the traceback) so one failing job does not stop others.

## Production daily-loop gate

Batch 12 and later coaching-delivery work depend on the production daily loop
containing real data, not just returning HTTP 200. Use the strict smoke mode
after setting Railway source/analysis variables and allowing or manually
triggering the jobs:

```bash
API_URL=https://api-production-e2bc7.up.railway.app \
SMOKE_DEVICE_TOKEN=<active-device-token> \
SMOKE_STRICT_DAILY_LOOP=1 \
python3 scripts/smoke_daily_loop.py
```

Strict mode fails unless `/api/v1/daily-loop` has all of:

- non-null `dailyMetrics`
- non-null `sleep`
- non-null `morningAnalysis`
- Hive `thermalState.latestTemperatureC`
- weather `thermalState.overnightLowC`
- weather `thermalState.overnightWindMaxMph`

Required Railway variables for this gate are `ENVIRONMENT=production`,
`GARMIN_EMAIL`, `GARMIN_PASSWORD`, `GARMIN_TOKENSTORE`, `HIVE_TOKENSTORE_B64`,
`SUPABASE_SERVICE_KEY`, and `ANTHROPIC_API_KEY`. Hosted
deployments should also set `GARMIN_TOKENSTORE_B64` after an interactive
bootstrap because Railway's app filesystem is not a durable Garmin tokenstore.
The app has not read `HIVE_EMAIL` / `HIVE_PASSWORD` since Batch 348 (Decision #434):
Hive's SMS MFA means a password login only ever texted the account phone.

## Garmin sync

**Common failures:**

| Symptom | Cause | Recovery |
|---|---|---|
| `garmin activity poll failed` with `LoginRequiredException` | garth token cache expired or missing | Run `PYTHONPATH=apps/api apps/api/.venv/bin/python scripts/bootstrap_garmin_tokenstore.py --env-output /tmp/garmin-token.env`, paste/set `GARMIN_TOKENSTORE_B64` in Railway, then restart |
| `garmin activity poll failed` with `GarminConnectTooManyRequestsError` | rate-limited by Garmin | Wait 5–10 minutes; the next hourly poll will retry automatically |
| `activities: 0` in success log consistently | garth token cache present but stale | Refresh `GARMIN_TOKENSTORE_B64` with `scripts/bootstrap_garmin_tokenstore.py` or delete the local `GARMIN_TOKENSTORE` path before re-bootstrap |
| Activities sync but time-series empty | activity does not have power/HR data | Expected for indoor strength or GPS-only activities |

**Confirming sync health:**

```bash
# Tail for the hourly poll event
railway logs --service api | grep "garmin activity poll"
```

Success looks like:
```json
{"event": "garmin activity poll complete", "profiles": 1, "activities": 1, "timeseries_samples": 5040, "analyses_generated": 1, "analyses_existing": 0}
```

## Hive sync

**Common failures:**

The poll resumes from the refresh token in `HIVE_TOKENSTORE_B64` and never logs in
with a password (Decision #434). Its `job_runs.reason` names what is wrong:

| `job_runs.reason` (log event) | Cause | Recovery |
|---|---|---|
| `hive_reauth_required` (`hive_reauth_required`, `reason=refresh_token_rejected`) | Cognito rejected the stored refresh token: it expired, a password change or sign-out revoked it, or (before Batch 351) the refresh lacked the device key the token is bound to. The traceback's message carries Cognito's own reason | Re-seed: run `scripts/bootstrap_hive_tokenstore.py --env-output hive.env` from a private terminal with the account phone to hand (it texts one code, checks the new token with the poller's own refresh, then writes the file); set `HIVE_TOKENSTORE_B64` in Railway outside 06:00–11:00 London (it redeploys) |
| `hive_not_configured` | `HIVE_TOKENSTORE_B64` is missing | As above |

Re-seed, end to end (25 Oct 2026; no SMS code was needed, and the script registers the
device as remembered when Hive asks for it): run
`apps/api/.venv/bin/python scripts/bootstrap_hive_tokenstore.py --env-output ~/hive.env`,
then, outside 06:00–11:00 London and only while `DATABASE_URL` is current,
`cut -d= -f2- ~/hive.env | tr -d '\n' | PATH="$HOME/.nvm/versions/node/v20.20.2/bin:$PATH" railway variable set HIVE_TOKENSTORE_B64 --stdin --service api --environment production && rm ~/hive.env`.
The Railway CLI is installed under nvm's Node 20, so a plain `railway` is not found.
| `hive_poll_failed` (`hive temperature poll failed`, with a traceback) | Anything else: Hive or Cognito unreachable, or a changed Hive API | Read the traceback; a passing outage clears on the next poll |
| `readings: 0` in success log | Hive API returned no devices | Check that the token was seeded from the Hive account that owns the thermostat |

Hive's sign-on page changed format on 2026-10-20 and pyhiveapi 0.5.16 cannot read it.
The poller no longer reads that page (a token blob records the Cognito client that
issued it; older blobs use the known one); only the bootstrap does, in either quote
style, falling back to the known ids. The 20–24 Oct 2026 nights have no readings:
the poll reads only Hive's live value, so a gap cannot be backfilled.

**Confirming sync health:**

```bash
railway logs --service api | grep "hive temperature poll\|hive_reauth_required"
```

## Morning weather sync and analysis

The 06:30 Europe/London job runs weather sync first, then triggers morning analysis for each profile.

**Common failures:**

| Symptom | Cause | Recovery |
|---|---|---|
| `morning weather sync failed` | Open-Meteo unreachable | No action needed; Open-Meteo is keyless and usually recovers within minutes. Analysis will generate the next morning when the job runs again |
| `morning analysis failed` with `stage: "brief"` (per-profile) | `ANTHROPIC_API_KEY` missing or invalid, or Claude API error. Since Batch 302 the morning itself is stored: Home shows the colour, the notices and the plan, with "Couldn't finish your written brief" | Verify `ANTHROPIC_API_KEY` in Railway env; check Anthropic status page. "Try again" in the app, or the 11:00 job, writes the brief into the stored morning |
| `morning analysis failed` with `stage: "grade"` | The morning could not be graded or stored (a database or packet error), so there is no colour: Home shows "Couldn't finish your brief" | Read the traceback on that line |
| `morning brief follow-through failed` with `stage: "ride_changes"` | The ride proposals failed after the morning was stored. On the check-in path no brief is written over them | Read the traceback; "Try again" re-runs the proposals and the brief |
| `morning analysis failed` with `no_daily_metrics` | Garmin sync has not run yet for today | Wait for the next hourly Garmin poll or run a manual trigger |
| Analysis `analyses_existing: 1` in log | Analysis already generated for today | Expected; the 06:30 job is idempotent |

**Confirming analysis health:**

```bash
railway logs --service api | grep "morning weather sync"
```

Success with analysis:
```json
{"event": "morning weather sync complete", "profiles": 1, "days": 7, "analyses_generated": 1, "analyses_existing": 0}
```

If `analyses_generated: 0` and `analyses_existing: 0` after the 06:30 window, look for a preceding `morning analysis failed` line with the traceback.

## Post-workout analysis

The hourly Garmin poll detects new rides and generates post-workout analysis once per activity.

**Common failures:**

| Symptom | Cause | Recovery |
|---|---|---|
| `post-workout analysis failed` per-profile log | `ANTHROPIC_API_KEY` invalid, or Claude API error | Verify key; the next hourly Garmin poll will retry for activities within the last 3 days |
| `analyses_generated: 0` after a ride | Activity was a strength session (wrist HR) — excluded by design | Expected; strength recovery is excluded per data-quality rules |
| Duplicate analyses | Should not occur; `activity_id` idempotency guard prevents it | If seen, check for duplicate `analyses` rows with same `activity_id` |

## Zwift workout delivery

Workout delivery is output-only: the app proposes a workout from
`planned_workouts`, approval records the explicit human gate, and only then does
`push` create an intervals.icu calendar event. Garmin remains the only activity
ingestion source.

Required Railway variables:

- `INTERVALS_API_KEY`
- `INTERVALS_ATHLETE_ID` (no default since Batch 338: unset, the rail is off)
- `INTERVALS_BASE_URL=https://intervals.icu/api/v1`

Operational notes:

- Push uses `POST /api/v1/workout-delivery/proposals/{proposal_id}/push`.
- `.ZWO` fallback is available from
  `GET /api/v1/workout-delivery/proposals/{proposal_id}/zwo`.
- Cadence-critical repeats are emitted as individual steps, not an `IntervalsT`
  repeat block, because Zwift overrides cadence on repeated blocks. PC Zwift
  cadence override behaviour still needs manual verification before treating
  cadence as locked.

## Evening nudge and monitoring alerts

These jobs send web push notifications and write audit rows to `analyses`.

**Common failures:**

| Symptom | Cause | Recovery |
|---|---|---|
| `evening sleep nudge failed` | VAPID keys not configured | Set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_CONTACT_EMAIL` in Railway env |
| `sentCount: 0` in audit row | No push subscription registered, or push service rejected | Expected until user has subscribed in the PWA settings; not a job failure |
| Thermal alert not fired at >20°C | No recent Hive reading (stale by >2 h) | Stale-source alert fires instead; check Hive sync |

## Coach chat: an answer that did not reach the phone

A coach answer is stored whether or not the phone is still connected, so "it did not answer"
usually means the request was cut, not that nothing was written. Railway's edge log says which
(kept 7 days to the hour, per deployment; `--since`/`--until` are needed for anything older
than the last hour):

```bash
railway deployment list --service api --limit 40 --json
railway logs --service api --http --json --lines 2000 --filter '@path:/api/v1/coach/messages' --since 2026-11-26T09:10:00Z --until 2026-11-26T09:30:00Z <deployment-id>
```

- `httpStatus` 499 with `totalDuration` 120000 is Vercel's proxy: it gives up on a request
  after 120 seconds. The timestamp is when the request ended, not when it began.
- 499 with a shorter duration is the phone, or the network in between.
- No access line from uvicorn for a POST whose turn is stored means the same: it logs nothing
  for a client that has gone.
- `coach_answer_usage` (app log) gives the model time; add about 4 seconds before it.
- `coach_question_repeated` (app log) is a question sent again and answered once
  (Decision #517): `waited` says whether it joined an answer still being written.
- A turn's `created_utc` in `coach.brief_messages` is when the question arrived.

## Backup

The daily 03:00 UTC backup calls `pg_dump` and writes a compressed custom-format
`.dump` archive to `backup_dir` (default `/tmp/garmin_coach_backups`), keeping the
most recent `BACKUP_RETENTION_COUNT` (7).

Restore with `pg_restore`, not `psql` — the archive is not plain SQL:

```bash
pg_restore --clean --if-exists --no-owner --dbname "$DATABASE_URL" coach_20260803_030000.dump
```

**If you ever need to run a manual dump by hand** (ad hoc diagnosis, a
one-off copy before a risky change), use the same scoped form the service
uses — never a bare `pg_dump "$DATABASE_URL"`. An unscoped dump against this
project pulls in a co-tenant app's schema and the 300 MB
`coach.activity_timeseries` table, which is exactly what spent the org's
5.5 GB egress quota in 36 nights (DECISIONS #262, 2026-08-04 incident):

```bash
pg_dump --format=custom --schema=coach \
  --exclude-table-data=coach.activity_timeseries \
  --file coach_manual_$(date -u +%Y%m%d_%H%M%S).dump \
  "$DATABASE_URL"
```

**Notes:**

- `coach.activity_timeseries` rows are deliberately excluded (`--exclude-table-data`);
  the table definition is restored empty. It is ~85% of the database and is the one
  table replayable from upstream — refill it with `garmin_history_backfill`. Everything
  authored (analyses, check-ins, plans, profile, chat) is included.
- `pg_dump` must be at least the server's major version. Supabase runs PostgreSQL 17,
  so the image installs `postgresql-client-17` from PGDG rather than bookworm's 15 —
  a mismatch aborts every run with `server version mismatch` (this silently broke the
  backup for five nights from 2026-07-29).
- **Durable since 2026-08-04:** Railway volume `api-volume` (5 GB) is attached to service `api`
  at `/data/backups`, and `BACKUP_DIR=/data/backups` is set, so archives survive redeployment.
  Before this, `BACKUP_DIR` defaulted to the container's ephemeral `/tmp` and every archive was
  lost on the next deploy. A verified run writes ~7.4 MB.

  **Off-site cadence / RPO / RTO:** once a week after the Sunday restore drill
  passes, download the newest archive from the Railway volume and store it in an
  encrypted off-site location that is not Railway or Supabase. Keep at least the
  latest four weekly copies. This gives a stated backup RPO of **24 hours for
  data still on the Railway volume** and **7 days for a platform-loss event that
  takes Railway with it**; the practical RTO target is **4 hours** once a
  PostgreSQL target and app env are available.

  Pull the archive from the volume:

  ```bash
  railway volume files --volume api-volume list /
  railway volume files --volume api-volume download /coach_20260804_030000.dump ~/somewhere/
  ```

  Encrypt before it leaves the operator machine or lands in long-term storage,
  for example with age:

  ```bash
  age -r "$BACKUP_AGE_RECIPIENT" \
    -o ~/secure-backups/checkmark/coach_20260804_030000.dump.age \
    ~/somewhere/coach_20260804_030000.dump
  ```

  Treat a downloaded archive as sensitive health data: it holds every analysis,
  check-in, plan and chat message. Do not leave plaintext copies in temp
  directories or shared folders.
- `pg_dump` failure writes an `AuditLog` row with `action_type=backup_failed`,
  emits `scheduled backup failed`, emits the structured `operator backup alert`
  log with `kind=backup_failed`, records a failed `job_runs` row where possible,
  and exits 1 under the external runner. Wire Railway/GitHub/provider monitoring
  to that non-zero exit or structured log. `settings.admin_alert_user_id` still
  does not cover backup alerts: that push is for brief-generation failure, and an
  ops alert must never land on Mark's phone.
- Batch 371 (live 7 Nov): `python -m src.run_scheduled backup-drill`
  checks the genuine offsite GitHub workflow proof. The reviewed-main workflow
  downloads/decrypts both weekly B2 archives, restores them into a fresh local
  PostgreSQL 17 cluster on its temporary runner, checks data/exclusions and
  destroys the cluster. No Neon account or restore URL is needed. Missing,
  stale or failed proof fails the job and emits the operator backup alert.
  Initial real proof `42383640116` passed for both archives on 7 Nov; the actual
  deployed evidence poll recorded it. No restore URL is used in production.
- Supabase point-in-time restore is a **paid-plan** feature; on the free plan these dumps
  are the only backup that exists.

## Egress budget monitor (proxy, not the provider meter)

Supabase has no public Management API for egress bytes — only the account
dashboard shows the org-wide meter. `services/egress_budget.py` is therefore a
**leading-indicator proxy**: `EgressBudgetMiddleware` sums `Content-Length` on
every API response into a UTC-day-scoped in-memory counter
(`response_byte_counter`), and the `egress-budget` job (every 15 min,
`run_egress_budget_check` in `scheduler.py`) drains it, adds today's backup
archive size (the one *exact* known contributor), and compares the running
total against the shared **5.5 GB** org cap already blown once (DECISIONS
#262, 2026-08-04). Staged thresholds: 50% warning, 85% critical.

- Each run's delta is persisted as a `job_runs` counter (`job_name=egress-budget`)
  so a container restart between flushes only loses that one delta, not the
  day's running total.
- An alert only logs (`operator egress alert`, `kind=egress_budget_<stage>`,
  same `provider_log_or_external_monitor` route as backup alerts) when the
  day's highest stage *increases* — a sustained overage does not spam a new
  alert every 15 minutes, but the job keeps reporting `degraded` (exit 1 under
  the external runner) for as long as the day stays over the warning stage.
- Treat a stage crossing as "go check the Supabase dashboard," not as proof
  the org is over — this counts bytes served, not bytes read from Postgres,
  and undercounts across a container restart between flushes.

## Dependency gotcha — `cryptography` on an Intel Mac

From 50.0.0, `cryptography` publishes macOS wheels for **arm64 only**. On this Intel Mac a
`pip install -r apps/api/requirements.lock` therefore falls back to the sdist and tries to
compile against OpenSSL and Rust, which fails without those toolchains. Linux is unaffected
— 50.0.0 ships manylinux wheels covering both ubuntu CI and the Debian bookworm image
(`cp39-abi3-manylinux_2_28_x86_64` satisfies Python 3.12), so CI and production install a
prebuilt wheel normally. The local `apps/api/.venv` can stay on an older build for running
pytest/ruff/mypy; it is not what ships.

## Manual job trigger

APScheduler does not expose an HTTP API for triggering jobs. To run a job on demand:

1. Open a Railway shell: **Dashboard → service `api` → Settings → Shell**.
2. Run the job function directly:

```python
import asyncio
from src.scheduler import run_morning_weather_sync
asyncio.run(run_morning_weather_sync())
```

Or use a one-off Railway deploy with a command override.

## Health endpoints

```bash
# Liveness — returns sha of deployed commit
curl https://api-production-e2bc7.up.railway.app/api/v1/health

# Readiness — returns 503 if DB is unreachable
curl https://api-production-e2bc7.up.railway.app/api/v1/health/ready
```

Use `health/ready` in Railway healthcheck config to prevent routing traffic to a container that cannot reach the database.

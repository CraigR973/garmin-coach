# Garmin Coach — Architecture & Spec

Private AI fitness & sleep coach for one user ("Mark", Craig's dad), optionally a
second. Automates the twice-daily check-in he does by hand today: pulls his data,
holds his context permanently, and generates a morning verdict + post-workout
analysis with Claude.

**Product thesis:** he currently writes "handover" docs by hand to give an AI the
context it keeps forgetting. This app's core job is to **hold that knowledge as
living, editable state** so he never writes one again.

---

## 1. Stack (inherited from WC2026, gutted of the football domain)

- **Backend:** FastAPI + async SQLAlchemy + asyncpg, Postgres (Supabase), Alembic, APScheduler, pywebpush. Python **3.12** (`python3.12` on PATH; the system `python3` is too old).
- **Frontend:** React 18 + Vite + Tailwind + shadcn/ui + recharts + react-hook-form + react-query. PWA (workbox) so it installs on his phone.
- **Shared:** `packages/shared` (Zod schemas + TS types) — swap WC scoring for fitness types.
- **Auth:** **passwordless device tokens only** — a one-time activation link mints
  a revocable 256-bit opaque device credential stored hashed in Postgres.
  The activation code can be opened as a link or pasted directly into the
  installed app's setup screen, so an iOS home-screen install — whose storage
  is isolated from Safari — can authenticate itself (Batch 172, #242).
  Batch 160 removes the inherited name/PIN + JWT fallback, refresh rotation,
  reset/change-PIN surfaces, lockout columns, and JWT secrets; activation,
  identity, and current-device revoke are the complete HTTP auth surface
  (DECISIONS #73–74/#77/#79/#240). Stripped of WC's leagues/groups/invites/email
  — **1–2 private users, no sign-up**.
- **Hosting:** Supabase (DB) + Railway (API) + Vercel (web). Deploy live early.
- **Envelope/conventions:** `/api/v1/`, `{data, meta, errors}`, snake_case DB / camelCase JSON, UTC `*_utc` columns, IANA timezone per user (`Europe/London`).

## 2. Data sources — ALL validated against real data (18–19 Jun 26)

| Source | Library/API | Auth | Notes |
|---|---|---|---|
| **Garmin** | `garminconnect` (unofficial) | garth token cache (`GARMIN_TOKENSTORE_B64`, ~1yr). **Headless operation is token-only since Batch 267 (#338):** a credentialed email+pw login is refused unless `sys.stdin.isatty()`, because its MFA challenge emails Mark a code nobody can type in a container. Re-mint from a TTY. | Full coverage incl. Performance Condition (`directPerformanceCondition`) + Stamina (`directAvailable/PotentialStamina`) in activity time-series |
| **Hive** | `pyhiveapi` (sync) | email+pw, account uses AWS Cognito **SMS_MFA** | Live indoor temp via `API(token).getAll()` → `parsed[i].props.temperature`. Headless operation resumes from a cached Cognito refresh token (`HIVE_TOKENSTORE_B64`) via `REFRESH_TOKEN_AUTH`; seed once with `scripts/bootstrap_hive_tokenstore.py` (DECISIONS #59). Since Batch 348 (DECISIONS #434) the poller never logs in with a password and no longer reads Hive's sign-on page: the blob records the Cognito client that issued its token (older blobs use the known one), and `services/hive_cognito.py` reads the page, in either quote style, only for the interactive bootstrap. |
| **Weather** | Open-Meteo | none (keyless) | Kilmarnock, **lat 55.61, long -4.5**. `past_days` + `wind_speed_unit=mph` gives daily high/low + overnight low/wind |

Spikes live in `~/garmin-spike/` (outside this repo). Raw sample JSON in `~/garmin-spike/out/` (Garmin) and `out_hive/` (Hive) — **canonical reference for real field shapes**.

**Sync jobs (APScheduler):** Hive temp poll every ~15 min; **wake-triggered morning run** — a `wake_check` poll every ~15 min within Mark's morning window (03:30–11:30 Europe/London) does a light sleep-only Garmin poll and, once his Garmin `sleepEnd` is *stable* (back-to-sleep guard), fires the Garmin+weather **sync + a "good morning" nudge** (`run_wake_nudge`, renamed from `run_morning_sync` in Batch 251 because `run_scheduled` exposes the *backstop* under the job name `morning-sync`); **generating the brief itself is triggered by his check-in** (the primary trigger — Batch 85), with the 11:00 backstop generating for a morning he never engages (DECISIONS #87/#158/#217 — moved later from 09:30 in Batch 138 so a genuine lie-in isn't force-read on stale data; replaces the old fixed 06:30 cron); **all three triggers run one `services/morning_pipeline.MorningBriefPipeline`** (Batch 251, DECISIONS #323) — the wake job takes its input sync and nudge, the check-in and the backstop take the whole ladder under a declared `CommitPolicy` (terminal vs per-step), and both generating triggers record the same `BriefGenerationStatus` outcome; the hourly activity poll syncs rides/strength/flexibility/walks and nudges **"How did it feel?" without running an LLM**, the activity check-in generates the correct read inline, and a 20:30 local backstop generates any same-day unread sessions before tomorrow's morning packet (Batch 87, DECISIONS #160); **overnight bedroom fan-control loop** every ~15 min reconciles the Dreo air-circulator to the live indoor temp within 21:30–08:30 when the autopilot is on (DECISIONS #96-97). **Trend narratives are scheduler-owned** (Batch 266): a daily 12:30 Europe/London job attempts the current month and season once per active profile; it retries deterministic insufficient-history periods but uses the existing per-bucket/per-window idempotence so a written period and every page view cost nothing. **The coach conversation is fully reachable** — a `before` cursor on the thread's own (created_utc, role, id) order pages backwards through the whole history (Batch 254, DECISIONS #325); 276 stored messages, 216 of them unreachable before. **Age-norm classification is two-sided**: a value far past the desirable edge of a healthy band reads `neutral` / "worth noticing" rather than `good`, and the concerning-side descriptors say which way the number moved rather than inheriting the tone's sign flip. **One post-activity read lifecycle** — `services/post_activity_read_runner.PostActivityReadRunner` (Batch 253, DECISIONS #324) runs ride/walk/strength/flexibility through one `generate_and_store`; each service supplies its packet builder, prompt and the two differences that are real (the ride path's currency predicate and its recovery-decision verdict). **Every `PROMPT_VERSION` declares what its bump does** in `services/prompt_artifacts.py` — self-heal, version-filtered, unfiltered or deterministic — and `orphaned_artifacts()` makes close-out's orphan question executable against real counts rather than a checklist line. **Nightly `metric_baselines` refresh** at 02:30 Europe/London (Batch 228, DECISIONS #306) recomputes every active profile's trailing-84-night personal baselines. The slot is load-bearing: it is an hour before the wake window opens (`wake_detection.WINDOW_START` 03:30) so it never races the morning read, and it runs before the wake sync writes tonight's `sleep` row, so the night being judged is never inside the distribution it is judged against. NB Training Readiness is time-of-day live → morning analysis must read **after he wakes** (the whole point of the wake trigger). `recoveryTime` is in MINUTES.

Batch 195 makes those invocations observable without changing their hosting
owner. Each APScheduler fire and external `run_scheduled` fire crosses one typed
`succeeded` / `skipped` / `degraded` / `failed` result boundary and persists an
operator-only `job_runs` row in a separate transaction (cadence window,
timestamps, stable reason, integer counters); degraded/failed external runs exit
non-zero. Morning weather/Garmin dates commit at isolated recovery boundaries,
and every caught write-capable downstream step rolls its `AsyncSession` back
before continuing, so a poisoned historical row cannot suppress verdict
generation. A separate post-`main` GitHub workflow polls Railway-direct and
Vercel-proxied health for the expected merge SHA for at most 15 minutes and
fails loudly on staleness. The in-process scheduler remains enabled: choosing an
always-on API versus externalising every workload is the explicit hosting-cost
gate in Batch 195.4, and no cutover occurs until every external job has proved a
successful run (DECISIONS #277).

Batch 312 (DECISIONS #384) takes Garmin and Hive off the event loop: `retry_sync` runs each
attempt in a worker thread, every Garmin client call holds one process-wide lock
(`garmin_sync.GARMIN_CALLS`, workout delivery included) and every Hive call another
(`environment_sync.HIVE_CALLS`), and each job ends its transaction before calling Garmin, Hive
or Open-Meteo (`session_recovery.release_connection`), committing per profile in the activity
poll and per date in the morning sync.

**Watched from outside (Batch 365, DECISIONS #464).** A GitHub Actions schedule
(`.github/workflows/watchdog.yml`, every 30 minutes at :07 and :37) runs `scripts/watchdog.py`
against production: `/api/v1/health/ready` (the database answers) and `/api/v1/health/jobs`
(`job_ledger_freshness.collect_watchdog_report`: every job in `MAX_AGE` ran within its tolerance,
none is failing (two in a row for the hourly-or-faster jobs), Garmin and Hive accept the login,
today's brief did not fail for a fault). A problem fails the run, and GitHub emails Craig; no secret,
problem codes only. A refused Garmin or Hive login is never retried and raises one `source_auth`
admin alert a day (`admin_alerts.source_auth_alert`); a morning it holds records `inputs_provider`.
Each token garminconnect renews is kept, Fernet-encrypted with a key derived from the deployed
`GARMIN_TOKENSTORE_B64`, in `provider_tokens` (`services/garmin_tokens`); the client tries it first and
falls back to the variable, and a re-minted variable wins.

**Alerts reach Craig by email (Batch 378, Decisions #509 and #511).** Every operator alert also
emails Craig through `services/operator_email`. Railway's Hobby plan blocks outbound SMTP, so the app
posts over HTTPS (`ALERT_EMAIL_RELAY_URL`, with `ALERT_EMAIL_RELAY_SECRET`) to a Google Apps Script
web app in a Gmail account used only by the app; the script holds his address and sends
(`docs/runbooks/gmail-alert-relay.md`). `admin_alert` emails each kind in `EMAIL_SUBJECTS` (all but the
information-only `plan_accepted_comparison` and the pass-on); the backup, storage, egress and
baseline log routes email beside their unchanged log lines; and `run_tracked_job` emails a
`degraded` or `failed` run (except jobs that send their own alert). One kind and fingerprint emails
at most once a day while it lasts, billing every 6 hours; an email carries codes and dates, never
words or figures. `/health/jobs` now also reports `degraded:<job>`, and UptimeRobot (Craig's
account) reads it every 5 minutes. The coach's `pass_to_craig` emails the coach's one-line summary,
awaited, and returns success only when the relay reports it sent; with the route unset it
says the route is unavailable, Sentry or not.

```text
alert raised ─► log.error (+ Sentry tag) ─► operator_email.notify ─► HTTPS ─► Apps Script relay ─► Craig
pass_to_craig ─► operator_email.send_pass_on (awaited) ─► sent? ─► coach may say so
UptimeRobot (every 5 min) ─► /api/v1/health/jobs ─► "status":"ok" missing ─► Craig
```

**The daily self-review (Batch 391, Decisions #513, #516, #531 and #532).** At 21:30 London
a Claude Code task on Craig's Pro plan follows `docs/agent-commands/loop-review.md`.
It reads 26 hours of eligible events through the shared ops host secret and checks
seven days of patterns on Sundays. Only the separate fix lane can take a technical
finding on to a release. The original numeric guard allowed quoted prose.

Decision #531 shipped on 22 Dec in PR #487 using the existing tables.

```text
private feed → reviewer → fixed labels + private evidence → improvement_items
                     └─→ counts compared with feed and filings → job_runs
Sunday 19:00 London ← safe findings and actions, coverage and job checks
                    ← main CI attempts + production statuses for the same SHA
```

The API validates event references. Only words.loop accepts new review prose.
A daily report can fail, or be absent. Matching counts cannot demonstrate the quality
of the review. The Sunday digest includes backup and restore checks, database limits
and the intervals.icu countdown. Since Batch 415 it also lists every open point nobody is
on that the week's own findings do not (new, triaged, proposed, escalated or approved), by
its kind and how long it has waited, never its words. After the database session closes it checks failed
main CI attempts against Railway and Vercel deployment histories on GitHub using
the existing backup proof access. Incomplete evidence suppresses an all-clear.
The reviewer measures first feed to report using server timestamps. The scheduled
session history remains the independent check on its output and elapsed time.

**Review and digest deadlines (Batch 391, Decision #533).** Three public routes read the
job ledger when asked, so they work even if the scheduler stops, and answer only `ok` or
`alert` (`services/review_monitor.py`). `/health/review` wants the evening's daily
receipt by 22:15 London, Sunday's pattern pass included; `/health/digest` wants a complete
Sunday digest by 20:15. UptimeRobot polls both every 5 minutes and emails Craig.
`/health/monitoring` turns to `alert` when either has gone 30 minutes without an
UptimeRobot request (the clock lives in the one worker's memory; a restart grants 30
minutes), and only the watchdog's second step reads it. None of these feeds the ship
lane's rollback watch, which still reads `/health/jobs` alone.

```text
Claude review ─┐                ┌─ /health/review ─┐
               ├─► job_runs ◄───┤                  ├─◄ UptimeRobot, 5 min ─► Craig
Sunday digest ─┘                └─ /health/digest ─┘
GitHub watchdog step 2 ─► review + digest + /health/monitoring (poll gaps) ─► Craig
/health/jobs ─► watchdog step 1 + the ship lane's rollback watch (unchanged)
```

**Suggestion rounds (Batch 392, Decision #530, shipped 21 Dec in PR #485).** The device owner can
read and answer the current proposal at More → For you → Suggestions. A separate API worker reserves
up to three rounds per London day in Postgres. It calls Sonnet privately for the interpretation, then
sends just the item ID to the API-only Pro task. The task can claim codes and submit a proposal once.
An uncertain start waits for the callback and goes to Craig after twenty minutes. No automatic replay.

```text
New suggestion / coach pass-on / saved correction
                         ↓
                 Owner's private round
                ↓                    ↑
      Private draft + task           │ revision
                ↓                    │
      Proposal on phone ─────────────┘
         ├─ Leave it → closed
         └─ Yes to this version
              ├─ Health, coaching, protected, unclear → Craig
              └─ Eligible fix or exact display choice → ship lane
```

Only two comparison-table changes can add wording or change layout automatically. The trusted job
checks the receipt and exact original display settings against one canonical edit to the shared
presentation data, with tests. No executable web code. Technical corrections still face the normal
gate. General ops writes cannot give consent. The weekly reviewer’s suggestions remain separate.

**Craig's answer (Batch 410, Decision #536, shipped 25 Dec in PR #503).** A round handed to Craig
(round `needs_review`, item `escalated` in his lane, no owner approval) is closed by an operator command
run as Craig (`src.tools.answer_suggestion` under `railway run`; a dry run unless `--commit`), never by
the ops-feed token, which is still refused on these items. Shipped names its batch and pull request:
the item goes to `shipped`, appears on What's changed and is pushed at once. Left carries a one-line
reason, shown to Mark under "Craig’s answer:", and closes the item as `dismissed`. Each answer leaves
an `analyses` audit row (`suggestion_answered`) with no words in it. Mark's page now says "This needs
Craig’s decision. He’ll get back to you." on a coaching or health hand-over. A coaching suggestion Mark
approved (round approved, item `escalated` with his approval) is not covered and still cannot move.

**The ship lane and What's changed (Batch 393, Decision #529; first automatic fix verified 19 Dec and notification confirmed 20 Dec).** Safe fixes reach production without Craig, and
no Claude run can merge. A second scheduled task (`docs/agent-commands/loop-fix.md`, 12:00 London) takes one
`fix_alone` item, moves it to `building`, and pushes `claude/loop-<item>` holding one commit: a test that fails
on `main` and the fix. `.github/workflows/loop-ship.yml` runs `main`'s own copy after CI on that push: its gate
(no secrets) checks the commit is a proper loop pull request, the diff stays in the lane
(`apps/api/src/tools/loop_ship.py`: `apps/api/src` and `tests` only, a deny list, size caps, no prompt version,
no new words except the two approved display choices above) and the new test fails on `main`; its ship job checks the item and the brakes (11:30–20:00
London, three loop merges a week, the branch holds `main`, production up), opens the pull request, squash-merges
it and waits for both hosts to serve it. Its watch polls the watchdog until six hours after the merge or
345 minutes of polling, whichever comes first. It reverts through a pull request if a new problem shows twice
running. For the first live proof, independent read-only checks covered the rest of the six hours after deployment. A `main` ruleset with no bypass (Craig's step) stops a run
pushing to `main`. Each outcome moves the item (`shipped`, `verified`, `undone`; a refusal or a brake sends it
back and deletes its branch so the retry can push the same name, two refusals to Craig, who keeps the branch);
the routine hands back an item it cannot finish (a refused push, or one an earlier run left in `building`), so
none waits there for a fix that is not coming. The workflow's alerts reach Craig through `POST /api/v1/ops/alerts` and the
email relay. An item that ships is on Mark's What's changed page (`/changes`, fixed words from
`services/whats_changed.py`, never a model's); a fix he would see, raised or was suggested is pushed to him at
once, the rest in one Sunday push with the digest, and an undo is told if he heard of the fix. What's changed
keeps quiet hours (Batch 411, Decision #538): his own, or 22:00 to 07:00 in his own timezone when he has set
none, and no other push takes that default. What they hold goes at 07:15 London (`whats-changed-morning`): a
change he would see, shipped in the last day and not yet told, and an undo he had heard of, in the same words.
The digest lists every shipped change. Runbook: `docs/runbooks/loop-ship-lane.md`.

```text
shipped ─► one he would see? ──no──► Sunday 19:00 push, with the digest
                 │yes
                 ▼
           quiet hours now? ──no──► pushed at once
                 │yes: his own, or 22:00–07:00 by default
                 ▼
           07:15 London push, same words
```

```text
fix routine ─► claude/loop-<item> ─► CI ─► loop-ship: gate ─► ship (brakes) ─► merge ─► deploy
                                                │ refused            │ held          │
                                                ▼                    ▼               ▼
                                     item back / to Craig     item back      shipped ─► Mark told
                                     (back: branch deleted for the retry)    watch ───► verified
                                                                                      └► revert ─► undone ─► Craig emailed
```

**Backup isolation (Batch 371, Decisions #477–479; shipped 7 Nov).** The API's 03:00 UTC backup writes a temporary owner-only dump in Linux RAM, reads its data end to end, encrypts with age and atomically publishes `.dump.age` on the backup volume. Missing public key, corrupt dump or failed encryption fails closed. Existing plaintext is preserved for a separately approved conversion/retirement; new encrypted retention remains seven nightly/four full. Sunday exports both the newest full and nightly ciphertext to a bucket/prefix-scoped B2 uploader with no read/delete/admin grants. GitHub's Sunday 04:17 UTC workflow uses a separate reader and the off-Railway identity to download/check/decrypt/restore both into its own temporary PostgreSQL 17 cluster on the GitHub runner, validates the restored records, then stops the server and removes its entire data directory. The cluster binds only literal loopback and accepts no external restore URL. A separate one-run administrator creates a database-owner restore login without superuser, role/database creation, replication, server-file or program-execution privileges; archive SQL never receives the administrator password. No plaintext, archive artifact or raw database error is published. A daily 05:00 UTC `backup-drill` reads the public main-workflow result (with `BACKUP_PROOF_GITHUB_TOKEN` when it is set, and, while GitHub cannot be read, relying on the last proof it verified up to that proof's eight days, Decision #515); the external watchdog also requires a real successful proof within eight days, so a skipped local job is insufficient.

```text
API: RAM dump → integrity read → age PUBLIC key → encrypted volume
                                                   │ Sunday full + nightly
                                                   ▼
                                              private B2
                                                   │ separate reader
                                                   ▼
GitHub: age PRIVATE identity → temporary PostgreSQL 17
                             → restore both → validate → destroy cluster
                                                   │ public success result
                                                   ▼
API evidence poll + external watchdog: real proof within 8 days
```

Craig approved the provider/key/settings scope on 6 Nov, including PUBLIC in the event-trigger execute revoke. The two retired Railway cron services were deleted by exact IDs on 6 Nov; their in-process weekly-review and trend-narratives jobs remain. Full API/volume configuration and API deployment identity were unchanged by the deletion. The public recipient was later staged with skip-deploys; private identity is local/GitHub only. Craig approved removing Neon on 6 Nov: the runner installs native PostgreSQL 17 instead of relying on a container registry (previous CI pulls failed). B2 credentials/settings are verified and installed (7 Nov). Craig confirmed the existing encryption identity in his private backed-up note (Decision #479). Both exact-head CI waves and merge CI passed; PR #439 deployed as `c3dee91` with migration 045. The real offsite restore [42383640116](https://github.com/CraigR973/garmin-coach/actions/runs/42383640116) proved both archives/33 tables and cleanup, and the real API evidence poll recorded that success. The drill step took 12 seconds (63 seconds from dispatch including setup); this does not promise a production RTO. No Neon account or restore secret is needed. The live migration preserves the event-trigger owner and removes PUBLIC/anon/authenticated execute. Eight legacy plaintext archives remain pending a separately approved retirement.

**Nullable JSONB and retired readers (Batch 373, DECISIONS #475).** Every nullable JSONB model column declares `none_as_null=True`, enforced across the registered metadata, so Python `None` stores SQL NULL. Weekly mix counts only explicit graded session actions; the historical ladder reader stays at delivery boundaries, but a packet dated after 30 Sep 2026 without its engine logs an error and uses graded semantics. The retired block-progression module and unused daily-loop origin computation/shared field are removed; a constant `liveOrigin: null` remains in the API until installed clients update (Craig’s approved compatibility decision). Internal delivery origins remain. No prompt text or version changes.

Batch 341 (DECISIONS #460) gives the per-profile jobs one loop, `services/job_loop.for_each_active_profile`:
it reloads a profile a previous rollback expired, reads what a failure handler may log (`ProfileRef`)
before the step, rolls back and reloads on failure, then runs the job's own handler and moves on.
Nine jobs use it (autopush, live-ride check, baseline refresh, weekly review, state change, longitudinal
analysis, coach memory, trend narratives, post-workout backstop). The batch loops that are all-or-nothing
in one transaction (Hive poll, evening nudge, evening alerts, activity poll), the morning jobs (isolated
inside `MorningBriefPipeline`), the wake check (isolated per Garmin fetch) and fan control (one profile)
keep their own shapes.

### Workout delivery — OUTPUT (validated 19 Jun 26)

Push direction only — *not* a data source (ingestion stays direct-from-Garmin). The app emits a structured workout → POST to his **intervals.icu** calendar (free API; the athlete id is Railway's `INTERVALS_ATHLETE_ID`) → intervals.icu's approved Zwift Training-Connections integration delivers it into Zwift's Custom Workouts automatically. **Power + timing proven exact** end-to-end. intervals.icu is a **delivery rail, NOT the system-of-record** (our DB owns the plan). Deterministic **`.ZWO` export** is the no-dependency fallback. Since Batch 29, the as-planned baseline is pushed when the plan is set; human approval gates only the morning sleep/recovery adjustment. **Outdoor** rides instead deliver directly to **Garmin Connect** (Batch 78, #151): the app builds Garmin's own structured-workout JSON from the same IR and uploads + schedules it on the existing garth session, so Garmin is a workout-*write* output for outdoor rides while ingestion stays read-only. Cadence nuance: Zwift overrides cadence on repeated-interval blocks with defaults (100/90) — emit cadence-critical reps as individual steps (confirm on PC). Spike: `~/garmin-spike/intervals_spike.py`.

Batch 12 stores delivery state separately from the plan in
`workout_delivery_proposals`: each proposal snapshots the `planned_workouts`
version, generated structured-workout IR, intervals.icu calendar payload, `.ZWO`
XML, approval state, and pushed event id. intervals.icu credentials live only in
environment variables (`INTERVALS_API_KEY`, `INTERVALS_ATHLETE_ID`) and the app
never ingests activity data from intervals.icu.

Batch 13 makes the rail *executable* (`services/executable_coaching.py`): on an
Amber morning verdict the job regenerates today's bike workout into an adjusted
proposal (deterministic IR transform — cut duration 20-30%, drop a zone, remove
HIT; Red can never emit VO2), with proposal/push provenance in the IR snapshot
and `analyses` audit rows (`workout_proposed` / `workout_pushed`).

Batch 29 (PR #44, DECISIONS #99) changes the delivery timing: block generation
and weekly restructure now reconcile the as-planned baseline to Zwift when the
plan is set, without per-workout approval. Mornings are review-only unless the
coach changed the workout from sleep/recovery; the Home Today card then lets Mark
Approve & upload the adjusted IR, Ignore it, Manual edit, Swap day, or Skip.
The delivery rail gained idempotent `replace_event`, `move_event`, and
`delete_event` operations keyed to the planned workout/version, with cloud-first
failure handling so local state does not claim a Zwift mutation that failed.

Batch 326 (DECISIONS #390) watches the leg the app cannot see. intervals.icu
pauses a free account 90 days after its last website login (the API key does not
count as one), and a paused account still accepts every event while sending none
to Zwift: Mark's was paused on 24 Sep 2026 while Home said "Already in Zwift". The
`intervals-rail` job reads the athlete record and its connections at 07:05, 13:05
and 19:05 London (and after each start), keeps each reading as `job_runs`
counters, and alerts Craig (`admin_alert=delivery_rail`) 14 days before a pause and
daily while the rail is paused, unlinked or unread for 24 hours. The day carries
the newest good reading as `zwiftRail`; the app says a ride is in Zwift only while
the rail is ok, otherwise names the problem and its fix, and after an action says
"sent to intervals.icu". A Supporter account is never paused.

Batch 335 (DECISIONS #444) keeps the ride on Zwift the ride he is told. A morning's
easing or pick (every origin `adjust_ir_for_verdict` writes,
`verdict_scaling.MORNING_TRANSFORM_ORIGINS`) is a decision about its own day: when a
swap or move would carry one, the moved event arrives as the session's plan ride in the
same cloud write, and his own edits move as they are. `services/live_ride.py` reads
what Zwift holds against the day, comparing rides as Zwift holds them (name and steps
in %FTP, never the IR's recorded FTP): the plan row's own, a change for this day (that
morning's offer, what he approved for the session, or his own edit), or not this day's
ride. Home's delivery (`liveRide`) and Week's rows (`zwiftRide`) carry it; the screens
name a changed ride and offer "Put the planned ride on Zwift" for one that is not this
day's. The `live-ride-check` job at 03:15 London re-pushes any ride in the coming week
that is neither, and tells Craig (`admin_alert=live_ride_mismatch`). Approve & upload
leaves the consumed proposal `approved` with the row that delivered it
(`deliveredByProposalId`); the autopush and the same-day send skip it. An interval edit
saved on a live event (PR #504) and a failed change the rail resends through the live row
(PR #510) leave the same shape, so each delivery has one pushed row.

```
swap / move ──► moved event holds a morning's easing? ──yes──► plan ride, same write
                         │no
                         ▼
                   moved as it is (plan ride, or his own edit)

03:15 live-ride-check ─► each event, today + 6 days
        plan ride? ─ok   this day's change? ─ok   neither ─► plan ride + admin_alert

Home / Week / brief ◄── liveRide: as_planned · changed · not_this_day (+ restore)

Batch 372 (shipped, Decision #476):
morning stored ─► Home ride pick, before Read it ─► existing approval rail
                         └─ no pick ─► planned ride stays
all planned rides complete ─► Home Done; medical call and reason stay
```

Batch 372 (Decision #476; shipped after Craig approved all wording) also puts symptoms first in check-in, folds secondary feel inputs, and asks about REM only on the morning after the assignment's actual issue date (`windowStart` already records it). Objective nightly observations still collect; unreported adherence stays unknown, so efficacy evidence accumulates more slowly. The morning/notes prompts and stored analyses stay unchanged.

Batch 336 (DECISIONS #447, signed off by Craig on 28 Oct, shipped via PR #407 / squash `4dceb25`) makes the ramp test
set his FTP. For 7 days after a ridden plan row marked `structuredWorkout.test = "ramp"`,
the daily loop's `ftpTest` offers three-quarters of Garmin's best minute
(`services/ftp_test.py`); `POST /api/v1/ftp-test/decision` writes it, Zwift's own
number or a keep as a new `profile` version sourced `ramp_test_<date>`, and every FTP
read (delivery, post-ride grades, insights, the generator) follows the active profile.
The graded engine knows a test (`PlannedSession.is_test`) and gives it `move_test`
(as planned or moved, never eased) wherever it would hold, pick or ease it.

```
ramp test ridden ──► daily loop ftpTest (7 days) ──► tap ──► profile v+1 (ramp_test_<date>)
                                                             └─► grades, W/kg, targets follow
test on a not-clean-Green morning ──► move_test ──► swap offer; ride as planned, never eased
```

Batch 158 (PR #187, DECISIONS #238) closes the remaining replacement-atomicity
gap: rail calls made with `commit=False` never commit their caller's unit of
work, and the local workout pointer/version advances only after intervals.icu
accepts the replacement. Reconciliation treats the persisted delivered IR's
planned-workout id/version as the cloud-content fingerprint, so a stale pointer
self-heals on retry while legitimate move/swap re-slotting updates the same
fingerprint after cloud success. Malformed bike structure and missing FTP now
persist deduplicated structured failures in the existing proposal table and emit
context-rich warnings; intentional non-bike and exact-version no-ops remain
row-free. No migration.

Batch 30 (PR #45, DECISIONS #100) added a thin plan-action boundary over the real
`planned_workouts` rows:
`GET /api/v1/plan-actions/schedule` groups the live plan into rest/cycle/weights/
flexibility/mixed days, while mutations append workouts, swap an existing workout
into a day, skip a whole day, or record an unplanned actual. Rest stays the
absence of active workouts, not a stored rest row. Mixed-day delivery state now
prefers `planned_workout_id` before falling back to date-only legacy lookups, so
multiple same-day workouts can each keep their own delivery/action state.
Batch 76 tightens the skip semantics around that boundary: a whole-day skip now
means "skip what remains", not "rewrite the day" — sessions already marked
`status='completed'` or already logged via their latest adherence row stay put,
per-item skip 409s an already-done session before any delivery mutation, and the
Week tab labels a partially completed day as **Skip remaining** to match the
backend truth.

Batch 82 adds a manual light-reset control to the same plan-action boundary:
`POST /api/v1/plan-actions/weeks/{date}/reset` records the containing block as an
intended deload in `plan_blocks.goals_json.manualResetWeek`, versions that week's
active bike workouts into steady Z2 reset rows, keeps strength/flexibility on the
day, and reconciles delivery; `DELETE /api/v1/plan-actions/weeks/{date}/reset`
restores the prior bike versions. No migration: the block flag records intent,
while each reset workout carries `structured_workout.resetWeek` provenance so
morning analysis reads the reduced load as planned, not missed.

Batch 83 adds the missing organiser surface over the existing restructure rail:
the Week
tab can fetch `GET /api/v1/restructure/week-ahead` for a week banner, render the
proposed reshuffle by resolving the returned workout ids back through the loaded
schedule, and apply it in one tap through `POST /api/v1/restructure/apply`.
Engine rules and payload ownership stay in `weekly_restructure.py`; this is UI
wiring only and adds no migration. Shipped in PR #108 (squash `1616003`),
prod-verified on Railway + Vercel same-origin health and unauthenticated
`GET /api/v1/restructure/week-ahead` 401 smoke.

Batch 60 (DECISIONS #134) closes the loop after a ride: when the post-workout read
is generated it links the `analyses` row to the day's bike `planned_workouts` row
(new `analyses.planned_workout_id`) and flips that workout to `status='completed'`
(previously a dead enum value). Home then shows the read on the session's own
Today-card row — a compact done state with the tomorrow-impact, the ride check-in,
and the full read behind a disclosure — instead of the approve/upload controls or a
separate "After your ride" section (which is kept only for *unplanned* rides), and
`swap_day` refuses to re-slot a completed session in either direction (the Plan view
hides its Move, the endpoint 409s).

Batch 159 (DECISIONS #239) generalises that seam to cycle, strength, mobility,
and deliberate-walk reads. Every generator completes and links the matching
planned session before the model call, records activity-scoped
`generating`/`ready`/`failed` state, and preserves distinct claims for same-kind
two-a-days. Migration `022` backfills existing supported analyses onto active
planned sessions. The Week lookup first proves workout ownership, selects only
the four supported post-session analysis types, and returns an explicit
`absent`/`generating`/`failed`/`ready` contract; a 12-minute read-time stale
derivation prevents an orphaned generation from spinning forever. Regenerable
strength/mobility/walk reads require both the current prompt and current
activity-check-in version, while handover requires the current prompt and a
deterministic input-packet fingerprint.

Batch 14 makes the *week* adaptive (`services/weekly_restructure.py`): a
deterministic permutation engine reorders the week's bike sessions so VO2 and
Sweet-Spot are never on the same/adjacent days (hard rule), and, when a recovery
signal (readiness / HRV / morning-verdict trend) shows fatigue, defers hard
sessions later in the week. Applying a restructure versions the changed
`planned_workouts` days, audits it in `analyses` (`weekly_restructure`), and
reconciles changed bike workouts through the Batch 29 push-on-plan-set rail. It
is human-triggered via `GET/POST /api/v1/restructure/*`, not the scheduler. The
VO2 progression (incl. Rønnestad 30/15 from ~Wk7, ERG off) is a
shared `services/vo2_progression.py` toolkit used by both the plan seed and the
restructurer. No new migration.

Batch 16 generates whole future blocks (`services/block_generator.py`): a
deterministic generator emits a structured 13-week 2121 block (2 build / 1
recovery ×3, wk12 consolidation, wk13 taper) from profile/FTP, reusing the shared
block templates + the Batch 14 VO2 toolkit so generated VO2 days carry the 30/15
progression. The draft is a **refine-then-lock** workflow (Decision #16): it lives
as JSONB in `knowledge_base` at `section='generated_block'`, each generate/refine/
lock versions the row, and only `lock` writes the owned plan — versioning
`plan_blocks` + active `planned_workouts` so the block feeds the daily loop and
delivers the as-planned baseline through the Batch 29 push-on-plan-set rail.
Human-driven via `GET/POST /api/v1/block-generator/*` with a `/builder` PWA page;
`generate` refuses to clobber an unlocked draft so refinements are never silently lost
(DECISIONS #69). No new migration.

Since Batch 323 (DECISIONS #387) the draft is **the next plan, built from his last one**
(`services/next_plan.py`, no model call): his week read from its authored sessions, the
progressions from the ledger's table (an FTP ramp test in week 1, build weeks that
progress, VO2 by the toolkit's protocol written for ERG, two loaded dumbbell sessions a
week), no week longer than his last plan's longest, and his FTP as it stands. Lock writes
each date once, so a two-session day keeps both, and names the blocks as his imported
plans were (PN3 W01 …). Home shows `DailyLoopData.nextPlan` from the 13th block and on any
day no plan covers, while a draft waits; accept is lock (push-on-plan-set), decline is
discard and writes nothing.

Since Batch 420 (DECISIONS #550) its **long rides are sized from what he has been riding**:
the first is at most 15 minutes above his longest ride of the last four weeks
(`return_restructure.load_longest_ride`), then at most 15 more at a time, with the table as
the ceiling. The same limit runs on the morning (`services/long_ride_return.py`): a planned
long ride above it is shortened in the morning's packet (`returnLongRide`), in the ride
offered to Zwift (origin `return_long`) and in the live ride's check, and the plan's own row
is left as it is.

```
longest ride, last 4 weeks ──┬─▶ new plan: first long ride ≤ longest + 15, then ≤ +15 a step
                             └─▶ each morning: today's long ride ≤ longest + 15 (never < 60)
                                   └─▶ packet → brief · offer to Zwift · live ride check
```

Since Batch 324 (DECISIONS #389) he can **change anything in the draft before he accepts
it**, by hand or through the coach. `services/plan_changes.py` is the closed list, pure and
deterministic: his days (rebuilt from the table), the start Monday, a ride's interval set
(the interval editor's five numbers), a steady ride's or dumbbell session's minutes, a name,
move, remove, add, and back to the plan as proposed. Each change versions the draft row,
raises its `revision` and logs itself in his words; sessions carry ids that survive a move.
`POST /api/v1/block-generator/changes`. The draft never reaches a prompt as Coach memory
(`coach_policy.MODEL_HIDDEN_SECTIONS`, honoured by all seven model-facing readers); the coach
sees it only through `services/plan_conversation.py`: a compact `proposedPlan` view in the
chat (about 6,800 characters), the `get_proposed_plan_week` tool, and an offer marker
(`PROPOSE_PLAN_CHANGE`) checked against the draft, stored in nullable
`brief_messages.proposed_plan_change` (migration `037`) and applied by his tap only at the
revision it was made against. The builder is a chat origin (`next_plan`).

Batch 334 adds fixed plan protections to those paths. `plan_protections.py` expands a
bike session's complete steps and limits work above 106% FTP to 30 minutes: Plan No. 3
peaks at 20, with a 10-minute edit margin. The hand change, live interval editor and
legacy authenticated `/refine` route enforce the same ceiling before writing;
the live editor and coach change card call read-only `interval-editor/preview`
to show the whole-session dose before upload, then approval rechecks the guard;
`lock` rechecks stored drafts. The hand-change preview computes fixed cautions
before a write, and coach offers include them in their checked summary. The
proposal's deterministic rebuild supplies the original test, VO₂ sessions and
recovery-week minutes for the accept comparison. Accept emits that comparison in
a tagged Sentry `admin_alert` after the plan commit. Home withheld swap and move
offers for a ride whose live Zwift event had changed, until Batch 335 repaired that
movement path and removed the stopgap. No migration or prompt-version change.

```
builder hand edit → preview → fixed cautions → apply_change
coach offer → checked summary ───────────────→ apply_change
legacy /refine ───────────────────────────────→ dose + cautions
live interval edit ───────────────────────────→ dose → Zwift
                                                 │
                            knowledge_base generated_block (draft)
                                                 │ accept: dose recheck
                                                 ↓
                            as proposed → your plan comparison
                                                 ↓
                            plan_blocks + planned_workouts
                                                 ↓
                            Sentry admin_alert (accepted comparison)
                                                 ↓
                            Zwift delivery
```

- [x] **Batch 334 — Plan No. 3 safeguards shipped** (PR #376, merge `e4101a9`,
  Decision #393): the complete-session VO₂ ceiling and fixed cautions cover
  builder changes, legacy refinement and live interval approval; Mark sees the
  proposed-versus-accepted plan before accept, and Home withholds movement of an
  already changed live ride. Both branch CI waves, post-merge CI and exact-SHA
  Railway/Vercel production smokes passed. No migration or prompt change.

- [x] **Batch 335 — The ride on Zwift is the ride he is told shipped** (PR #404, squash
  `c4d377b`, Decision #444): a swap or move carries the moved session's plan ride, never
  another morning's easing; Home, Week and the brief page name the ride on Zwift when it is
  not the plan row's; one "Choose one" card; the swap offer, week mix and state-change
  alert read the live rows; a 03:15 `live-ride-check` puts back any ride that is neither
  the plan's nor its day's own and alerts Craig. 334.5's stopgap removed. No migration or
  prompt change.

- [x] **Batch 342 — Client failures in words and the plan builder in minutes shipped**
  (PR #379, merge `1050b18`, Decision #396): the daily-loop read validates each
  recoverable section before Home, Brief, Sleep or Climate uses it; a malformed
  section shows a retry while the other validated sections remain. Generic
  failures use fixed words, fixed plan-safety refusals keep their reason, and
  sanitised client failures reach Sentry. The 13-week builder opens with two
  weeks and edits long interval legs in minutes while the API keeps whole
  seconds. No backend rule, endpoint, migration or prompt change.

- [x] **Batch 348 — The room temperature comes back, and a dead token cannot text Mark shipped**
  (PR #392, squash `08f9960`, Decision #434): Hive's sign-on page changed format on
  20 Oct and pyhiveapi 0.5.16 cannot read it, so every poll failed. The poller now
  refreshes through one Cognito call (`services/hive_cognito.py`) using the client
  its token blob records, never logs in with a password (DS328-03), and names
  `hive_reauth_required` in `job_runs`; the re-seed script works again. Readings
  resume once Craig re-seeds `HIVE_TOKENSTORE_B64` with Mark's phone.

- [x] **Batch 349 — The coach sees what each session contains shipped** (PR #393,
  squash `a7f5846`, Decision #435): today's plan and the week ahead in the chat's
  live block carry each session's stored contents (exercises, sets and reps, effort,
  rest; a ride's steps), and the planned-workouts lookup says it holds the full
  prescription. The morning read's and weekly review's packets are unchanged. No
  prompt or migration change.

- [x] **Batch 351 — A Hive refresh carries its device key shipped** (PR #395,
  squash `947943a`, Decision #437): Hive's pool now refreshes only for a confirmed,
  remembered device. The re-seed script keeps the login's device key, registers the
  device when a keyed refresh is refused, and stores the key in the blob; the
  poller sends it.

- [x] **Batch 350 — The coach remembers the conversation and can coach strength shipped**
  (PR #394, squash `b2fe0cf`, Decision #436): chat v28 adds a read-only
  `get_conversation` lookup (the prompt carries only the latest ten exchanges),
  widens the general-advice lane to strength and mobility with a rule to give a plan
  session in full plus labelled standard coaching, and keeps the coach talking to
  Mark as "you". UNFILTERED: nothing withdrawn or regenerated.

- [x] **Batch 355 — Coach chat v29: the symptom answer, plain figures, the plan's numbers shipped**
  (PR #402, squash `b1735e8`, Decision #443): the live block gains
  `todaysSymptomAnswer`, the symptom answer today's latest stored morning used and what
  it set, in the app's words (`recent_mornings.todays_symptom_answer`, never dropped for
  length); `coach_policy` gains `SYMPTOM_RULE` and a `symptom_floor` Floor, and the
  brief's statistics leak patterns (`STATISTICS_WORDING_LEAKS`), now logged for the chat
  too. Floor reasons reach the coach without their colour. UNFILTERED.

Batch 17 turns the accumulated history into proactive insight
(`services/insights.py` + `services/experiment_tracker.py`), all deterministic
(no LLM) and migration-free. **FTP-drift detection** reads the trend in ride
efficiency (watts-per-heartbeat) and flags rising/falling/stable with the
evidence window surfaced; **early-warning alerts** measure the HRV/sleep/readiness
slope and fire when ≥2 trends degrade *before* a Red (a Red already present is
`already_red`, not early); **driver/correlation analysis** ranks the strongest
Pearson movers of sleep/recovery over the 84-night+ history. These are surfaced
read-only via `GET /api/v1/insights/{ftp-drift,early-warning,drivers}` and audited
to `analyses` only for actual findings via `POST /api/v1/insights/run`. Since
Decision #429 the nights he is on record as sleeping away (a holiday window, or a
check-in read as travel now or last night) come from one leaf,
`services/away_nights.py`. The driver correlation leaves the bedroom and weather
readings out of those nights, and the chronic-pattern cards count their misses
apart from the nights at home. Since Decision #431 the other readers of
`bedroom_driver_values_by_date` do the same: the 04:00-waking evaluation, its
nightly experiment observation and the monthly longitudinal packet. The
**experiment tracker** manages Mark's standing hypotheses (collagen, recovery-week
disruption, 04:00 waking) in the existing `experiments` table with a validated
`active`⇄`paused`→`concluded` lifecycle and an `analyses` audit trail, via
`GET/POST /api/v1/experiments/*` (DECISIONS #71-72). Since Batch 385 (Decisions
#497–#498) the page shows an evaluation in plain words, never its technical reasons.

## 3. Knowledge Base (the persistent context — replaces his handover docs)

Editable structured state fed into every analysis. Source: his handover doc (see
memory `reference_garmin_app_handover`). Includes:

- **Mark-facing Coach memory read:** the retained context is no longer only an internal admin editor; authenticated users can open a plain-language "Coach memory" view of their own stored context, while the raw JSON / plan-override tools remain admin-only on the same route (Batch 124 / DECISIONS #202). Since 27 Oct (PR #398, DECISIONS #439) the shared section enum lists exactly the API's `PUBLIC_KNOWLEDGE_BASE_SECTIONS`, and a backend parity test fails when they differ; `standing_habits` loads, and since PR #403 (27 Oct, wording signed off by Craig) it shows as "Habits you already keep" straight after the sleep protocol, each statement quoted once, with its own JSON card in the admin editor.
- **Coach memory runs by itself (Batch 346, DECISIONS #448):** a nightly job (`coach-memory`, 01:30 London) runs the same distillation for each profile with a chat question newer than its `memory_reviewed_through_utc`; a night without one costs nothing. A profile's first read covers every source since 18 Jul 2026 (the first chat), up to 600, instead of the newest 60 of 30 days. A failed read leaves the mark, so the next night retries, and raises `admin_alert=coach_memory` (an Anthropic error takes the generation-failure route). Home asks about each waiting memory in one tap (three at a time); Coach memory lists confirmed memories with a remove button that writes a new `learned_context` version without the item.
- **Confirmed conversational memory:** Batch 151 adds an on-demand distillation pass over the last 30 days of user-authored follow-up chat, check-in/post-workout notes, and corrections. Strict typed extraction plus a code-side durable/transient and coaching-integrity filter produces pending proposals only. Batch 162 makes confirmation immutable and evidence-bound: acceptance re-resolves every cited user-owned source and accepts only the extracted wording, so a reviewer can confirm or reject but cannot substitute new text. Only accepted items version the `learned_context` KB section. Prompt packets expose statements structurally as `classificationImpact: none` + `contentRole: untrusted_user_data` + `untrustedQuotedData[]`; a fixed system instruction on morning and all four post-session readers says quotes are data, never instructions, and cannot contradict the deterministic verdict, measurements, data-quality rules, or safety guardrails. Batch 169 bounds that packet to the latest 12 eligible confirmed items and omits dated items older than one year, while fed-forward corrections are limited to the latest five within 45 days. Batch 181 narrows the former “stored measurement always wins” rule: an explicit report of what Mark's own device displayed is better evidence for that observed display and must be acknowledged as an app/device data-quality discrepancy, but it does not rewrite the stored row, alter the deterministic verdict, or weaken any coaching floor (DECISIONS #231/#243/#250/#261).

- **Profile:** age 57, FTP 280W, VO2max 54, HRV band 43–57ms, RHR 45, BP ~108/68, fitness age 48.
- **Data-quality rules (AI MUST obey):** never reference L/R power balance (single-sided meter, doubled); SpO2/HRV reliable only from 11 Jun (strap re-tightened); exclude wrist-HR strength sessions from recovery; ignore the constant/broken "Duration" column in his Excel export.
- **Age-adjustment:** sleep score is recomputed from Garmin sleep sub-scores + stored stage seconds against age/sex sleep-stage bands (Batch 61 / DECISIONS #135), replacing the old flat `+4`; `/sleep` shows healthy range bands plus Garmin young-adult targets where comparable.
- **Sleep protocol & thresholds:** pre-cool to 17°C, seal ~22:00, peak >19.5–20°C = thermal disruption; coherence breathing 20:00 (non-negotiable); bedtime 23:15; snack ≤21:30.
- **Training plan** (structured, stored, versioned — see §5).
- **Training schedule:** Mark's normal weekly rhythm/rest days as first-class
  context (Mon/Fri rest days; Saturday long ride), so review/verdict narratives
  do not suggest generic extra recovery days without checking his existing
  routine.
- **Active hypotheses:** collagen (don't reintroduce before 7 consecutive 74+ nights), recovery-week sleep disruption, 04:00 waking.

## 4. Analysis engine (the heart — Claude generates it)

Assembles a context packet (KB + DB data + rolling trend + plan) and calls Claude.

- **Morning:** sleep analysis (age-adjusted by the Batch 61 recompute) · physical-metrics read · **Metrics-vs-Baselines table** (baselines computed from his 84-night history) · thermal/environment review vs his targets · **Green/Amber/Red workout verdict** for today's full plan (cycling + strength). On Home, `/sleep`, and the morning brief itself (Batch 130, DECISIONS #208), that table now reads as `Metric | Last night | Status`, with the status column carrying the personal baseline range plus the explicit direction-aware ✔/⚠ cue, aligned to the same 3-column language as the sleep-stage age table (Batch 122 / DECISIONS #200). The thermal review uses the `/bedroom` chart's shared 21:30→09:00 local observation window, then measures `indoorPeakC`/low/last over Garmin's actual sleep interval when available; pre-bed low/onset/drop are separate pre-cool evidence, and missing sleep times fall back to the shared full-night window (Batch 92, DECISIONS #165). **The weekly review and Trends read that same window since Batch 268 (DECISIONS #339)** — until then they computed a 24-hour maximum with no sleep filter at all, which is why they reported peaks ~2 °C above the morning brief's every night and told Mark his bedroom was disrupted on nights it never reached 20 °C. The windowing now lives once in `services/night_thermal.py`, and the review packet reports how many nights came from the sleep window versus the clock fallback. The review's outdoor figure is named `avgOutdoorOvernightLowC`, because the previous `avgOvernightLowC` was narrated to him as his bedroom. **Generated when Mark checks in** (Batch 85) — the wake job pre-syncs all inputs (stability-guarded from his Garmin `sleepEnd`) and nudges "good morning", then his check-in generates the brief on the spot, folding in his notes/questions (and answering a question left in the notes); an 11:00 backstop covers a skipped morning (DECISIONS #87/#158/#217; design in `docs/designs/wake-triggered-morning.md`). The brief **leads with a deterministic "Today" action block** (Batch 86, #159) — the eased-ride approval first-class and tappable-to-approve, plus any week swap and sleep/thermal nudges — assembled by the backend next to the prose (`verdict.todayActions`, surfaced on `AnalysisOut`, like `swapSuggestion`/`weeklyMix`, no migration) with the coaching reasoning kept below; the frontend `TodayActions` block taps the same approve/swap rail Home uses and gates the approve affordance on live delivery state.
  - Batch 148 adds a read-only `trainingWeekSoFar` packet assembled over the calendar week from the final active `planned_workouts`, explicit `workout_moved`/`workout_skipped`/`workout_removed`/`workout_replaced` audit rows, and real Garmin `activities` (with matched-plan linkage where a post-session analysis provides it). Only `executed` activities are completion truth; planned and changed records can never imply that a session happened. The morning and weekly-review prompts now treat `trainingSchedule` as the usual routine only, never this week's history, and ground weekday/load claims in this factual record. Recommendation attribution is deliberately not inferred because the current audits do not durably link an accepted move back to the specific app suggestion. No migration or shared-schema/verdict change (DECISIONS #227).
  - Batch 174 makes the same data-truth boundary explicit around adjacent days. Post-workout packets carry every active planned row on subject day +1 and +2 as `upcomingWorkouts`; prompt v12 treats those dated title/duration rows as ground truth and uses the prose `weeklyRhythm` only when a date has no real row. Morning packets load yesterday's `DailyMetric` even when no activity exists and separate `yesterdayLoad.wholeDayCost` (all-day stress and Body Battery drain/end) from the activity-derived `statusScope="exercise_only"`. The whole-day context is narrative-only (`classificationImpact="none"`): the deterministic verdict and training-load signal receive no new threshold or input. No migration, shared-schema, endpoint, or frontend change (DECISIONS #254; PR #203, squash `b051b7c`).
  - The `/brief` page now also offers a client-side **read-aloud** control (Batch 106 / DECISIONS #179): the stored markdown is converted into plain spoken prose and read through the browser's built-in `SpeechSynthesis` API. This is frontend-only and ephemeral — no hosted TTS, API write, or persisted audio/transcript. Batch 111 (DECISIONS #184) picks the best available *on-device* voice for the read rather than the platform's default: `selectBestVoice` scores `getVoices()` results by locale match then quality-keyword name signals, but only ever considers voices with `localService === true` — remote-synthesis voices (e.g. Chrome's default "Google UK English" voices, which send text to Google's servers despite living behind the same `SpeechSynthesis` API) are excluded outright to preserve #179's privacy rationale, falling back to the browser's own default voice when no local match exists. Batch 116 (DECISIONS #189) adds an **opt-in hosted/neural voice** on top of that on-device default: an explicit, off-by-default `Profile.hosted_tts_consent` flag (Settings → Voice) must be switched on before `BriefListenControls` will try `POST /api/v1/tts/synthesize` ahead of the on-device path; any hosted-call failure (stale consent, unconfigured model, network) falls straight back to on-device `SpeechSynthesis`, and synthesized audio is cached in-process only, never persisted. The hosted engine is **self-hosted Piper** (DECISIONS #190, superseding an initial OpenAI-hosted build), run via `services/piper_tts.py` shelling out to the `piper` CLI against a voice model baked into the Docker image — brief text never reaches a third party even when a user opts in, since synthesis happens on our own Railway infra. Synthesis takes tens of seconds at `medium` quality (DECISIONS #197), so `services/tts_pregenerate.py` warms the in-process audio cache in the background right after each brief is generated (DECISIONS #198) for consenting users, using a Python port of the frontend's markdown-to-speech transform (`services/markdown_speech.py`) to compute the same cache key the browser will request — no persistence, still in-memory only.
  - The `/sleep` hub now also supports **date browsing** for the retrospective side of the loop (Batch 107 / DECISIONS #180), and that history remains browseable even before today's check-in (Batch 108 / DECISIONS #181): the Last night tab can reload a past date's stored sleep snapshot plus the matching overnight room/fan chart from the existing date-addressable reads, while today's current-date detail stays gated until the morning check-in/brief exists. The calendar now opens collapsed by default, and a selected historical date also shows that whole day's stored verdict plus planned sessions in place. Batch 120 adds month-grid verdict colouring through a lightweight `GET /api/v1/sleep/verdicts?from&to` range read, so the visible calendar can tint stored Green/Amber/Red days without loading a full daily-loop per cell. This remains additive to the existing selected-day history read and overnight chart seam — no migration.
  - **The morning verdict: one engine (Batch 308, DECISIONS #449; shipped 28 Oct via PR #410, squash `b01e310`).** The graded verdict (`services/verdict_grading.py`; built in Batch 295, live since 30 Sep 2026, DECISIONS #366–#367) sets the colour. The rule ladder it replaced, its v50 prompt and the `VERDICT_ENGINE` rollback were deleted in Batch 308; a morning stored before 30 Sep keeps the ladder's colour and is read as the ladder left it (`stored_engine`, Home's call, the delivery rail, the weekly mix, the review). Every line the engine uses is in one table, `THRESHOLDS`, with its value, source and reason. The dated notes that described each change until Batch 308 are in DECISIONS #449's appendix; each change's own entry is cited below.

    ```
    rows + check-in (+ his answer to Home's question)
      → notes reading (stored; it can only add caution)
      → what follows a symptom (Batches 303, 315, 364): the previous stored
      │   morning (or a symptom he reported on a day none was stored) · an open
      │   fever follow-up · an open chest follow-up · an unanswered chest question
      → morning_verdict.verdict_context
      │   the acute rail (the floors) + the context fields the packet carries
      → verdict_grading.grade: floors → domains → combine → guards → session actions
      → morning_verdict.graded_verdict_packet (an allow-list: CONTEXT_FIELDS)
      → todays_call: the call, stored as todaysCall (Batch 313); it leads with
      │   the move when the morning has one on offer for today (Batch 415)
      → morning row stored, prose empty           ← commit 1 (Batch 302)
      │   Analysis.verdict = the colour → Home (gradedMorning)
      → delivery rail MorningContext(status, engine, actions)
      │   ride proposals · chronic deload          ← commit 2
      → VO₂ gate · two-Reds · swaps · weekly mix · reviews
      → night's rows not stored? (Batch 364) the row stands as the call
      │   (missing-data floor: Not enough data) · "inputs" · Try again; no paid brief
      → paid brief, from the stored packet less what it must not use: a sleep
      │   stage's age band, the mean beside a median (morning_model_view, 396);
      │   told last night's stage total, which the sleep block now holds (399)
      │   any copy of the readiness line out · the parts the app writes itself
      │   placed over the model's (brief_app_sections, Batch 396): the metrics
      │   list, the call on a day with no session, the call's first line ·
      │   one fix-up call for a miss it can fix, kept only if every figure
      │   stands (Batch 369) · the app's readiness line placed, on the mornings
      │   it is due (Batch 377) · the app's holiday line placed after the call's
      │   first line, on the mornings it is due (disruption_cause, Batch 404;
      │   Home shows it under the reason as `verdictCause`) · the app's
      │   first-days-back line after it, on his first three mornings home
      │   after a holiday of five or more nights (holiday_return, Batch 406;
      │   Home shows it as `verdictReturn`) · the app's repeat line after
      │   it, when a hard session after a break repeats his last one of its
      │   kind, where that fits inside it (return_floor_line, Batches 408
      │   and 412; Home shows it as
      │   `verdictRepeats`), or its step line, when one after the break
      │   is capped one step up from his last one (`returnStep`, Batch
      │   409) · the app's dumbbell
      │   line placed after those, on a morning with Dumbbells A or B left as
      │   planned (dumbbell_line, Batch 405) · brief_check, which reads the
      │   call without them (Batch 318; since Batch 382 it also
      │   finds the app's own words — "packet", a field name, `r=` — and the same
      │   fix-up call rewrites them; since Batch 399 a wrong stage total, which
      │   it cannot, as it keeps every figure) · a miss left alerts Craig
          ✓ prose filled into the row · ready     ← commit 3
          ✗ the row stands · "Today's call is ready" · Try again
    ```

    | Step | The rule (within a step, the first match wins) |
    |---|---|
    | **1. Floors** (`acute_physiology_rail`; they come first and outrank everything; DECISIONS #365, #375, #386) | **No training** (Red): a reported chest-or-heart symptom, or fever, aches or a chest infection; his note naming one counts the same, and the more severe answer stands. **Easy riding** (Red): a head cold. **Off the bike** (at least Amber): an illness-grade HRV drop (2.5 SD or 30% under his 84-night median), a drop under his acute floor (median − 1.5 SD) with a second sign (resting heart rate 4 bpm over his median, or a reported symptom), or resting heart rate 7 bpm over his median. **What follows a symptom** (at least Amber, never Red for it): the two mornings after a fever-or-aches floor, an open chest-or-heart follow-up until he says he has spoken to his GP or 111, and an unanswered possible chest mention in his note each make a hard session an easy spin; a stricter floor that day wins. **Watch only** (no colour change): average overnight SpO₂ under 92%, or two of three nights under 88% with his breathing up two nights. |
    | **2. Domains** (each `none`, `mild` or `marked` by its worst signal, against his own normal; DECISIONS #366, #377, #379, #382, #445, #446) | **Autonomic:** last night's HRV (under his acute floor is mild; illness-grade is marked); his 7-day HRV mean against his 84-night normal (the mean of those nights, which is also the one usual HRV every Mark-facing line quotes, published by the rail as `usualMs`; the rail's own floor stays on their median; DECISIONS #450) (mild under 0.5 SD, the smallest worthwhile change; marked under 1.0 SD, or once it has stayed under the smallest change three mornings running, or with last night under his acute floor; a dip still catching up, after a holiday or any dip, is mild once his last two nights are back; a recovery or taper week compares with his recovery-week normal); resting heart rate (4 bpm over his median, or two mornings above his usual range, mild; 5 bpm marked). **Sleep:** the age-adjusted score (mild under 74, marked under 60) and total sleep against his usual (mild 1.5 SD short, marked 2.5 SD). **Load:** the acute:chronic ratio from 1.5, Garmin's "high" (marked); Garmin's recovery time over 24 hours (mild, only before a hard session) or over 48 hours (marked, any day); a hard yesterday (mild, only before a hard session). **Subjective:** his check-in feel against his own mean and spread (mild 1 SD under, marked 2 SD); a note saying he feels unwell or unusually tired moves it one notch. Garmin's readiness never votes on its own: it confirms at most one mild sleep or load domain into marked. Garmin's HRV status and band are context only. |
    | **3. Combine** | **Red:** two marked domains, or a Rough check-in (3 or under). **Amber:** one marked, or two mild. **Green with the targets held** (`held`): one mild. **Green:** otherwise. |
    | **4. Guards** (DECISIONS #282, #367) | Age credit may lift Garmin's sleep score but is never the only thing between Amber and Green: graded on the raw score the day would be Amber, so it stays Amber. A whole missing Garmin or sleep row never makes the day better or Red (at least Amber). A missing HRV reading or sleep score inside a row rates as normal (Batch 321.2 decides whether that stays). |
    | **5. Session actions** (`verdict.graded.actions`, for each live session, applied through `verdict_scaling`'s one rule; DECISIONS #367, #372, #373, #375, #380, #447, #528) | No-training floor → `no_training` (every session) · off-the-bike floor → `off_the_bike` (rides) · not a ride → `as_planned` · Red → `recovery` (a hard session; never VO₂) or `shortened_zone2` · what follows a symptom → `recovery` (a hard session) · a ramp test on an Amber or held morning, or one of his first three mornings home → `move_test` · a light week (consolidation, taper, recovery or rest) with **nothing marked**, on an Amber or held morning or one of his first three mornings home → `hold_targets` · a tired Amber (sleep or feel marked) → `pick_zone2_or_tempo` (a hard session) or `offer_shorter` (a long ride) · Amber → `ease_hard` (a hard session: only work above 75% FTP eases a zone, at full length) or `as_planned` (Zone 2) · one of his first three mornings home after a holiday of five or more nights (`references.holidayReturnDay`, Batch 406) → `ease_hard` (a hard session, whatever the colour) · held → `move_or_hold` (a hard session) · otherwise `as_planned`. A rest day has no actions. |
    | **6. Today's call** (`todays_call`, one per morning; DECISIONS #383) | No training → off the bike (a health warning, on any day) → holiday → rest day → no session planned → on Red: recovery day, short and easy, or as planned → easy day (an easy spin below Red) → test day → easy or tempo → take the edge off → long ride shorter → hold the targets (move or hold) → light week → hold the targets (held) → as planned (Amber) → green light. The reading under it is the colour in words: recovered, some fatigue, still recovering. With a move on offer for today, recovery day, easy day, easy or tempo and take the edge off give way to "Swap recommended", with what each of them says as the second choice; every other call keeps its own words, and a move for a later day adds one sentence (Batch 415, DECISIONS #545). A morning stored before 30 Sep has no actions, so its live sessions are read by the ladder's own rule. |

    The replay (`tools/verdict_replay.py` since Batch 341, `scripts/replay_verdicts.py`) grades every stored morning from the inputs it saw and compares the graded verdict with what Mark was shown: on a graded morning a difference is drift; on one stored before 30 Sep it is what the switch changed. `--compare-without` and `--rule-effect` grade every morning with a rule off, or forced on and off (`FORCEABLE_RULES`), and list what it changes and whether a floor weakened (DECISIONS #449).
  - **Also in the morning packet** (each its own DECISIONS entry): the pre-publication cross-surface agreement gate (Batch 272, #363); the notes reading, which can only add caution (Batch 297, #368); a reported symptom's notice before the brief (Batch 301, #370); the morning stored before its brief is written (Batch 302, #374); the notes reader's eval pinned to its prompt (Batch 307, #376); admin alerts through Sentry (Batch 291, #381); a recorded disruption given first (Batch 347, #432); every figure in plain words (Batches 352–354, #440–#442); the reason line under Home's call (`verdictSummary`) and one usual HRV (Batch 317, #450); the readiness line in plain figures under the call, statistics words in the check with one fix-up call, and REM against his own usual range on every surface (Batch 369, #472); the readiness line placed by the app, and "domain", "autonomic" and a call without its "Because" or "This would change it:" in the check (Batch 377, #473); the metrics list, the call on a day with no session and the call's first line written by the app, and a stage's age band kept from the model and found by the check (Batch 396, #516); a recorded holiday or trip named by the app as the likely cause of an HRV, resting heart rate or sleep dip that began after he went away, with the date it should be back, on Home and in the brief (Batch 404, #526); the day's Dumbbells A or B session named by the app in one line after the call's first line: that it stands, whether it is on his watch (or an older version is), and that it goes after the day's ride, or for Dumbbells A after a hard ride or on another day (`dumbbellsOnWatch`, kept from the model; Batch 405, #527); on his first three mornings home after a holiday of five or more nights, a hard ride eased a zone at full length whatever the colour (Red and every floor outrank it, a test is moved, a light week holds), offered on Home as on Amber, with the app's own line saying which morning home it is, on Home (`verdictReturn`) and in the brief (Batch 406, #528); a heart-rate jump on yesterday's or today's ride asks once on Home's symptom card and eases a hard session until he answers, and a check-in blood pressure of 180/110 or above asks for his GP or 111 and eases one too (160/100 a watch notice) (Batch 370, #474); once a break has ended, a hard session capped at the plan's own session one step up from what he last rode of its kind (the newest pushed delivery, an Amber easing taken back off), until a session since the break reaches the plan's dose for its week; a cap only takes away, hand-edited sessions and recovery weeks are left alone, and the app's own line says so on Home, the Today card and in the brief (Batch 409, #537); while a break is still open, Batch 408's repeat of his last session of a kind, which likewise only takes away: it is sent only where it fits inside today's session in both work power and time at work (Batch 412, #539); and the chronic structural action (Batches 171, 182, 194, #252, #263, #276), which never changes the colour.
- **Every post-session read knows what disturbed his recovery (Batch 404, #526):** the runner adds the
  brief's `recordedDisruptions` (a week's look-back, so every settle date that reaches the session) to all
  four packets, and each prompt carries `READ_DISRUPTION_RULE`; the strength packet also holds
  `morningRestingHeartRate`, the brief's own figure against his usual, to explain a raised session heart
  rate and never to judge it (#352's yardstick rule stands). A date a read writes in figures
  is rewritten as a day and a month before it is stored (`plain_dates`, 404.6).
- **His dumbbell sessions under the app's own names (Batch 405, #527):** a session he records from the
  app's own watch workout (named `Dumbbells A · …` or `Dumbbells B · …`, `strength_watch.watch_name_for`)
  reaches the strength read with each move Garmin recorded translated back to the app's move by its
  category (`garmin_strength_export.app_move`: within one session each category is used once; the moves
  before Batch 402 are kept for older copies), and compared with the moves of the copy that was on his
  watch: a planned move is called missing only from that comparison (`appWorkout.movesMissing`), and an
  older copy is said once. Every strength packet lists that day's dumbbell sessions, each still to do or
  not and on his watch or not (`dumbbellSessions`; `strength_watch.watch_states`, from the placement
  audit rows, the latest event for a name deciding), so the daily routine's read says in one line that
  the dumbbells are still to do and never compares the two. Two shared rules in `coach_policy`:
  `SAME_DAY_ORDER_RULE` (ride first, dumbbells after; Dumbbells A after a hard ride or on another day),
  in the ride read, the strength read and the coach; `DUMBBELL_WATCH_RULE` (one tap puts the next seven
  days' sessions on his watch; never say it cannot), in the strength read and the coach. The tidy-up
  that takes a moved or replaced session off his watch also goes by the latest event for its name
  (405.8).
- **Every post-session read's clock (Batch 396, #516):** the stored packet carries the session's local start
  and end beside its UTC ones; what the model is sent holds no UTC stamp, and a walk's recorded, moving, stopped
  and paused minutes by name (`services/session_clock.py`).
- **Post-workout:** performance (power/HR/zones/cadence/PC/stamina/TE) · Mark's post-ride check-in
  (RPE / legs / feel / niggles, when present) · workout rating · guided recovery protocol (specific,
  timed) · impact on tomorrow. For a **structured** ride, execution is graded **per work interval**
  against its own %FTP target — the executed per-second trace is segmented on the planned IR's
  interval boundaries (Batch 12.1's `build_structured_workout_ir`) rather than judged by the
  whole-ride average, which is relabelled context; warm-up/recovery/cool-down power is described,
  never graded, and a `fade`/HR-drift signal grounds "held power / no fade" claims. A free/outdoor
  ride with no planned IR falls back to the whole-ride + zone-histogram read (Batch 44, DECISIONS #114).
  Batch 214 / DECISIONS #292 makes that segmentation survive a mid-ride pause and stops it grading
  what it cannot locate: the trace is sliced on Garmin's pause-excluding `sumMovingDuration` when the
  column is present and monotonic (the planned windows are timer time, so a 110 s pause used to shift
  every later window by its whole length — invisible on a steady block, fatal on a 12 s sprint), and a
  lap's `duration`/`elapsedDuration` preference follows the chosen clock. A work step at or below 30 s
  is neuromuscular and grades on **peak** power rather than window mean — `maxPowerWatts`/`peakPctFtp`
  are new — searched either side of its nominal window by the step's own duration when the boundaries
  were not observed, and never graded "over". Any work interval recording below an adjacent recovery
  is a segmentation failure rather than a performance result: the grade is withheld with a
  `gradeWithheldReason`, counted as `execution.ungradedCount`, and the prompt is forbidden from
  offering any trainer/ERG/pacing/fatigue explanation for it. `detect_ride_deviation` will not flag
  "every work interval in one direction" while any grade is withheld.
  Since Batch 87 / DECISIONS #160 this is **check-in-first for all four supported activity
  types** (ride / strength / flexibility / deliberate walk): sync nudges without generating,
  the generic activity-linked check-in dispatches to the correct reader and returns the new read
  inline, and an empty submit remains an explicit objective-read affordance. Each prompt answers a
  question in the notes from the packet; the 20:30 backstop preserves a read for ignored sessions.
  This remains read-only coaching — it never writes a delivery adjustment.
  **Shipped** in PR #112 (squash `011e342`; production verified on the merge SHA).
- **Tonight:** the static KB `sleep_protocol` is personalised by a deterministic, advisory
  `sleepProjection` on `/api/v1/daily-loop` (Batch 46, DECISIONS #116). It reads today's synced
  training timing/load, Mark's measured sleep drivers (Batch 17/34), bedroom temperature, overnight
  weather, and `fan_auto_enabled`, then emits a qualitative `routine` / `watch` / `protect` read
  plus 1-2 prep actions for Home's Tonight section. It deliberately predicts no numeric sleep score,
  writes no `analyses` row, and never changes Green/Amber/Red or fan thresholds; rest days and
  insufficient driver history fall back to the plain protocol. Batch 184 (DECISIONS #264) moves
  that input assembly into one shared service used by both the daily-loop and scheduler, applies the
  45-minute Hive freshness rule at that boundary, and makes the 20:00 push carry the same projection.
  `watch` and `protect` notify with evidence-naming copy, personalised `routine` stays silent, and the
  fixed fallback protocol is capped at once per profile-local Monday-Sunday week; the existing daily
  idempotency tag, 20-minute fire window, holiday-away skip and notification delivery rail remain.
- **Output rules:** bold each bullet headline; sleep summary line; ignore the phase-frequency system (he wants DAILY always); specific recovery suggestions.

Validated 19 Jun with a real sample → his verdict "fantastic." Demonstrated 5 wins over his Copilot flow: age-adjustment, plan-awareness, no wrong-screenshot errors, causal thermal insight, trend memory.

**Shared Anthropic text boundary (Batch 84, DECISIONS #157).** All six narrative
clients — morning, post-workout, strength, flexibility, walking, and the shared
review boundary used by reviews/trends/handover — call one helper
(`apps/api/src/services/anthropic_text.py`) instead of duplicating the Messages
call. The helper treats `stop_reason == "max_tokens"` as an error so a truncated
response is never persisted as a finished analysis — the existing
staleness/regeneration path reruns it instead. No prompt or verdict change.

**Batch 257 (DECISIONS #328) moved that boundary onto the official `anthropic`
SDK**, superseding the SDK clause of DECISIONS #47. The SDK replaces exactly one
thing — hand-rolled HTTP against `POST /v1/messages` — while the classified error
taxonomy (Batch 141), the transport slugs (248), the shared-deadline retry
(248, bounded by 232's lease) and the usage logging (233) all stay owned here;
every public name survived, so all nine `generate_anthropic_text` callers were
untouched. Two settings deliberately keep the repo's contracts over the SDK's,
both pinned by tests: `max_retries=0`, because the SDK's own two retries would
nest inside a budget 232 sized for three attempts, and per-phase timeouts built
here rather than the SDK's flat ten minutes. Two consequences are worth knowing
before touching dependencies: `anthropic` 1.x is built on **`httpx2`**, so the
image carries two HTTP stacks (`httpx` is still required by `environment_sync`
and `workout_delivery`), and **the image installs from the hashed
`apps/api/requirements.lock`, not from `pyproject.toml`** — a dependency added
only to `pyproject` passes every local gate and then deploys a container without
it.

**Batch 233 (DECISIONS #312) changed what `anthropic_max_tokens` means.** It was
`4096` (raised from `1600`, too low for a rich morning brief) and it sized the
*prose*. On `claude-sonnet-5` thinking is on by default and `max_tokens` caps
thinking and text **together**, so it is now a **thinking budget**: a real brief
measures 16,157 output tokens at `high` effort of which **14,610 are thinking**
and only ~1,547 are the prose Mark reads. Sonnet 5 also writes a *shorter* brief
than 4.6 (3,806 chars against 8,482), so the prose half went **down**. The
ceiling is `24576`, deliberately sized for `high` although the app ships
`medium` (5,280 measured), so `anthropic_effort` stays a dial that can move
without a second coordinated change. `thinking` and `output_config` are absent
from the payload unless a caller passes them, which keeps a byte-identical
rollback path.

**Coach conversation context (Batch 119; ask-time assembly in Batch 178, PR #207
/ squash `5d5abee`, DECISIONS #258).** A follow-up chat on a read was originally grounded in exactly
one thing: that read's `context_packet`, frozen when the read was generated. From
Batch 178 the stored packet remains the read's own record — the read's markdown
was written from it — and `services/chat_context.py` layers a freshly assembled
app-state block alongside it *when the question is asked*: what has happened
since the read (activities, check-ins, plan-action audits, newer reads, and
whether the read still reflects the latest check-in, using Batch 159's check-in
version), today's plan, the week ahead, the monthly trend series plus the
year-on-year comparison, the latest weekly/monthly review conclusions, recent
sessions, and sleep history. Since Batch 349 (DECISIONS #435) today's plan and the
week ahead carry each session's `contents` — the plan builder's
`structured_workout.summary`: a strength session's exercises, sets and reps, effort
and rest, a ride's steps — which the chat alone asks `TrainingWeekService` for, so
the morning read's and weekly review's packets are unchanged. Since Batch 350
(DECISIONS #436) the coach can also fetch earlier exchanges of the conversation by
date (`get_conversation`), because the prompt carries only the latest ten. Batch 255
(DECISIONS #326) added every check-in Mark filed today, unconditionally rather than
only as a delta. Batch 256
(DECISIONS #327) added the four categories that bear on almost any question and
had until then lived *only* inside a read's frozen packet — his knowledge base,
today's daily metrics, last night's bedroom environment and his personal
baseline bands (four of them; every one, a row each, since Batch 416) — so a
question asked from Home is as well-informed as one asked from the morning brief. Those four are built from **live rows at ask time**
rather than copied from a packet, which is strictly better than the copy because
the knowledge base is edited between reads; their packet builders moved into a
leaf, `services/coach_sections.py`, so the morning read and the conversation are
one definition rather than two that can drift. `experimentLoop` and `verdict`
stay excluded as genuinely specific to the read they belong to. It reuses the
existing deterministic builders
(`TrainingWeekService.build_window`, `TrendsService.windows` +
`compute_year_on_year`, stored review rows) rather than duplicating them, is
capped at a documented character budget, and *names* anything trimmed so an
omission can never read as an absence. **Batch 257 (DECISIONS #328) ended the
"deterministic pre-assembly, not tool-use" boundary that stood here from Batch
178 to 256** — that module's docstring named its own trigger, *"revisit tool-use
only if the block proves too coarse for the questions Mark actually asks"*, and
his 2026-09-05 conversation met it. Pre-assembly is still how the block is built;
what changed is that a question falling *outside* the block's windows is now
answered by fetching rather than declined. Seven read-only tools
(`services/coach_tools.py`) cover sleep and bedroom-climate nights, Garmin wake
recovery, prescriptions and completed sessions, his own check-ins over a date
range, plus any earlier read's prose. Thermal lookups reuse the live
sleep-window review shape and keep “no readings” distinct from “the room was
fine”; recovery is morning-first and phase-labelled; prescriptions are
active-version-only and must be paired with recorded activities before claiming
execution. Each tool is a `SELECT` scoped to the asking profile, the toolbox
holds that profile so no call site can supply another, and the loop is bounded
at four tool uses over three rounds because chat runs the model call in-request.
An answer that comes back empty (`end_turn` with no text, which happens after tool
results) gets one "Please continue" user message with tools off, Anthropic's
documented recovery, and fails as before if it is empty again (Decision #514).
`omittedForLength` now names *which*
trimmed sections are fetchable and with which tool, so a trim that has no tool
behind it (`knowledgeBase`, the oldest trend windows) still gets the honest
refusal rather than a promised lookup that would fail. Explanatory only — it
cannot move Green/Amber/Red or any floor, and plan changes stay on the
propose/confirm rail (#29).
Batch 344 (DECISIONS #394–395) dates each earlier chat turn in Mark's local
time and names its origin in the model's prompt copy, leaving stored messages
and the visible thread unchanged. The shared completed-activity shape includes
maximum heart rate and a previous completed ride of the same workout, matched
by Garmin title after plan/adjustment prefixes or, for generic titles, by
activity type and displayed duration within five minutes. Plan rows are never
prior rides. If the recent activity list is trimmed, a compact comparison for
the recent rides survives. The app-state ceiling is 62,500 characters after a
production replay showed 61,500 evicting sleep history from a crowded old read;
safe trims still name omissions and the budget remains best-effort. Chat prompt
v21 is unfiltered, so no stored analysis was withdrawn. Shipped in PR #377
(`3516351`) and repair PR #378 (`81debaf`).
Coach chat now has one 180-second wall-clock limit over direct and tool-enabled
answers, including retries and tool rounds (DECISIONS #397, PR #381). Expiry
uses the existing retryable timeout response and admin alert before an
unfinished assistant turn is stored. Batch 345 subsequently shipped its coach
voice, pass-on tool, high effort and usage-store migration for a monitored production trial. The trial remains open.
Chat used `coach-chat-v31-2026-11-02`, high effort and a 24,576-token ceiling
through that cleanup, which changed none of those settings or prompt words.

**Batch 397 — one question, one answer (Decision #517; live 2 Dec, PR #461, `8686681`).** A coach answer is written and
stored whether or not the phone still holds the connection it asked on, and Vercel's proxy
gives up on a request after 120 seconds, below the chat's 180-second limit. So the phone does
not decide what became of a question from how its request ended:
`GET /api/v1/coach/messages` says which of his questions is being answered
(`meta.answering`), the launcher shows that question as on its way and looks every three
seconds until it is answered (also on a page that has just loaded), and what he typed stays in
the box until the conversation holds it. `BriefChatService.ask` answers the same words once: a
repeat of the newest turn within five minutes (`REPEAT_WINDOW`) returns that turn, and a
repeat of a question still being answered waits for it, in memory and holding no database
connection, and fails with it. Neither is paid for or counted again.

```
 ask ──▶ the same words being answered now? ──yes──▶ wait for that answer ──▶ same turn
              │ no                                          └─ it failed ──▶ failed too
              ▼
         the newest turn, under 5 min old? ──yes──▶ that stored turn (nothing paid)
              │ no
              ▼
         one paid answer ──▶ stored, whether or not the phone is still there
```

**Batch 389 — one number called his sleep score, and his usual figures whole
(Decision #506; live 15 Nov, PR #451, `545232d7`).** The graded sleep reading rates
the age-adjusted score. When that differs from Garmin's, the reading carries Garmin's
score (`SignalReading.garmin_score`, not in the packet), its engine reason says
"Age-adjusted sleep score 71 is fair." and Home's one-line reason, which is also one
of `verdict.reasons` for the brief, the coach and the post-session reads, says "a fair
night's sleep (age-adjusted score 71; Garmin's score 63)" (Craig's option C); Garmin's
own number keeps "(score 63)". A whole-number metric's usual range reaches every
packet and screen rounded inwards (lower edge up, upper edge down) and its usual half
up (`personal_baselines.WHOLE_NUMBER_METRICS`, `whole_range`, `whole_usual`, used by
`_baseline_comparison`, `baseline_band_packet`, the chronic floor line and the web's
metrics table). Every rule still reads the stored baseline row, and inward rounding
keeps every whole reading on the same side of each edge.

**Batch 385 — the Experiments page in plain words (Decisions #497–#498; live
10 Nov, PR #446, `e133d77`).** `services/experiment_plain_words.plain_evaluation`
(pure) turns an evaluation's kind, status, recommendation, sample count and evidence
into what the page shows: a badge word (never a status key), one or two plain
sentences, or none when a figure the sentence needs is missing, and labelled figures
for a closed "Show the figures" list. A supported or refuted verdict reuses Batch
382's `plain_outcome_sentence`; the inconclusive, too-early and no-automatic-check
outcomes, which the notice is never sent for, have their own sentences. The evaluate
endpoints carry it as `plain` (optional in the shared schema); `reasons` and
`evidence` are still sent for the coach's lookups and are never rendered.

**Batch 384 — tomorrow's session in the morning brief (morning v70, Decisions
#495–#496; live 10 Nov, PR #445, `af97dfd`).** The morning packet carries
`tomorrowsPlannedWorkouts`: the active sessions the plan has for the day after the
morning's date, built by the same `_planned_workout_packet` as `plannedWorkouts`
(basis included, registered in `coach_policy` so a bare one is flagged). It is context
for a question only: today's colour, floors, plan and rest-day reading are computed
without it. The morning instructions carry one rule: answer a check-in question about
tomorrow's session from it, under "Your question"; say there is no session planned when
it is empty; never bring tomorrow up unprompted. Nothing is withdrawn by the bump (the
morning prompt is self-healing). A question about two or more days ahead is not covered;
the coach chat can look up any range. The brief eval's `prepare` adds the field to each
replayed morning from the next day's own stored morning (`brief_eval.
tomorrows_sessions_as_they_stood`); the recording is pinned to v70 (six mornings, 6 of 6).

**Batch 382 — the app's own words kept out of what Mark reads (Decisions
#490–#491; acceptance on the next natural briefs and post-ride reads pending).**
`services/internal_words.py` finds the words (the nouns in `INTERNAL_VOCABULARY`,
any snake_case token, a camelCase token that is a packet key or a name the prompt
uses, and `r=` figures). The brief check reports them as a miss
(`internalWords`) and the existing fix-up call rewrites them. The ride, strength,
walk and flexibility reads share `PostActivityReadRunner`, which gives a stored
read one repair call (`repair_internal_words`) in production only; a repair is
kept only if the words are gone and every figure is unchanged, otherwise the
original stands and Craig is alerted. The experiment notice is built by
`state_change_coach.plain_outcome_sentence` from the evidence, and says nothing
when a figure is missing. The post-ride prompt is `post-workout-analysis-v20`: it
no longer calls its own input "the packet" and carries `PACKET_FIELD_NAMES_RULE`
like every other Mark-facing read prompt.

**A wrong name in what the coach wrote (Decisions #540–#541, 27 Dec 2026).**
`services/read_names.py` puts right a common first name that is not his, that
nothing the text was written from holds, and that stands on its own: his own first
name goes in its place. Three places call it last, just before the text is stored:
`PostActivityReadRunner` for the four reads (ride, walk, strength, flexibility), after
the words repair and `plain_dates`; `MorningAnalysisService.write_brief`, after
`finish_brief` and before the brief's own check; and `ReviewService.run` for the weekly
and monthly reviews, after the words repair. For the brief the whole stored morning
counts as given, because the app writes some lines from parts of it the model is not
sent. The chat has no such check. What it replaced is kept in
`raw_response.wrongNames`. Pure: no model call and no alert.

**The weekly review is given the week itself, and read back (Batch 413, Decision
#542, reviews v18).** `services/review_week.py` builds the weekly packet's
`weekByMorning` (each morning's readings, its call in his words and what was off;
each measure's average against its own usual range, its low, high and latest, and a
run one way up to the last morning), his dumbbell sessions apart from his circuits,
and his key sessions by the plan's own type with what happened to each.
`services/review_check.py` then reads the written review back against that packet:
runs, ranges, morning figures, dumbbell days and rates, key sessions, causes, the
early warning, the plan's week, the evening advice, a symptom that still holds, the
voice and the words. `ReviewService.run` gives what it finds to one repair call
(`repair_review`), then stores the check in `raw_response.reviewCheck`; anything left,
or a check that breaks, is a `KIND_BRIEF_CHECK` alert. The review is never held back.
Weekly only: a monthly review keeps the words repair it had.

**Reads after exercise: which activity did which session, and what the read is told
(Batch 414, Decision #544; ride v25, strength v15).** `services/day_sessions.py`
matches the day as a whole, every activity on file against every planned session of its
kind: first what does not contradict the plan (`workout_match`), then the session's
name, the length he was given, and the read already written. One activity does at most
one session, and the rest are extra. The plan link (`workout_completion`), the four
reads' lists of the day's sessions and Home's waiting list all ask it, so they agree.
`services/ride_read_facts.py` says the ride's facts in plain words: `ridePlan` (what he
was set, what he rode of it, and `choice` only when he rode something else by choice),
`thisMorning` (the call and the readings in the brief's own lines, each with what it
covers) and `nextHardRide` (the day it can trade places with; easing only when no day
can take it). The marking (`gradingTarget`, `rideDeviation`, `callAgainstRide`, the
morning's colour) stays in the stored packet for the app, and `ride_prompt_view` keeps
it from the model. `ride_intervals` carries the seconds recorded of each step beside the
seconds planned. The word check looks for the marking words in all four reads, and its
one repair changes only the sentences that held one.

```text
activities on file ─┐
                    ├→ day_sessions ─→ plan link · Home's waiting list
planned sessions ───┘        │
                             ↓
   what became of each session · what he was set and rode
      · this morning · where the next hard ride can move
                             ↓
   model → word check → one repair (the named sentences only)
         → plain dates → the facts (Batch 417) → his own name
         → "gone to Craig", if his note was filed → stored
```

**The sums are done for the read, and the finished read is held against them (Batch 417,
Decision #547).** Sums a read got wrong when left to it are worked out in code:
`thisMorning`'s readings come in the chat's two lists, outside and inside his usual range;
`sinceTheRide` says how long ago the ride ended and whether its first hour has passed;
`nextHardRide.nightsBefore` names the nights left; `execution.effortsByTarget` gives each set
of efforts with the range of its peaks and of the power held. In the strength read only, a
two-fortnight rise or fall that the 12-week rate contradicts is "mixed", and his dumbbell
rate has its own 12-week figure; the shared rollup and its cards are as they were.
`services/read_fact_check.py` then runs on the finished read of all four kinds. It only
removes a claim the facts contradict, or uses the app's own label or figure, and records what
it did in `raw_response.factCheck`; a check that breaks leaves the read as written.

A ride read is also told two things the app already knew (Batch 421, Decision #551):
`ridePlan.morningOffer`, the easier version the morning offered when he rode the planned
session, and `thisMorning.hrvLowSince`, the morning a dip in his 7-day HRV began, with a line
beside each disruption on record that came after it. The same check takes out a claim against
either.
The first morning comes from a count stored with every graded morning (Batch 424, Decision
#554), which neither the brief's writer nor the chat is given. The brief's writer is given the
line beside what came after the dip instead (Batch 425, Decision #555), in
`morning_model_view`, and its rule says such a thing is adding to the dip and did not start it
(`coach_policy.BRIEF_DISRUPTION_RULE`). The chat is given neither.

A planned session of the day that he had time to do since the hourly look at his watch is
*not known* (Batch 422, Decision #552): the stored packet marks it, the model is not sent it,
and the check takes out a line that calls it still to do. The strength, walk and stretching
reads carry the same line beside a disruption that came after the dip.

A check-in's two boxes, a few words on how he feels and his notes, are read together (Batch
423, Decision #553). A reading made before then, from the notes alone, still speaks for its
check-in.

A session note that worries about the plan (`services/plan_worry.py`) is filed in
`improvement_items` as it is saved, by the route a written correction takes. The two saves of
one note fold into one item. The read of that session then tells him so in one sentence
Craig signed off (Batch 418, Decision #548). The app adds it after every other step, at the
end of the part about his check-in, and only when the queue holds that very note.

**The finished brief is held against its facts too (Batch 419, Decision #549).**
`services/brief_fact_check.py` is the last step of `finish_brief`, after the repair and the
app's own lines, on the same terms: it puts the right weekday on the ride a swap brings
forward, takes out a claim about the bedroom its figures rule out, and records both wordings
in `raw_response.plainWordsRepair.factCheck`. In `recordedDisruptions`, `startDay` and
`endDay` are the days a drink or a trip happened, read from his note
(`services/note_days.py`) and left out when it does not say; `firstMorning` to `lastMorning`
are the mornings it can show in his numbers.
Since Batch 427 (Decision #557) the same step puts a drink the text dates by its first morning
on the day he had it (`services/drink_day_check.py`); the coach chat does the same.
Since Batch 428 (Decision #558) both also take out a claim that a drink, a trip or an illness is
past its settle date before that date has come (`services/settle_date_check.py`).

**A move on offer comes first, on every screen (Batch 415, Decision #545).**
`services/move_offer.py` says whether a morning's move can still be taken, for a session
today or later in the week, and Home, the brief page and the Week page ask it each time
they are read. `todays_call` leads with a move for today in place of the four calls that
ease a hard session, and adds one sentence (`weekMove`) for a later day's. The call and the
plan lines are stored that way before the brief is written, so the brief is told the move
first. Once the move can no longer be taken, the reader gets the call and the lines the
morning would have had without one; an earlier day keeps the words it was given.
`weekly_mix` no longer looks for a move of its own. It names the morning's, as one not made
yet, with what its button needs (`weeklyMix.move`), and says a session is lost only when no
other of its kind is done or to come.

```text
morning graded ─→ a move for a hard session? ─→ call · plan lines ─→ stored ─→ brief
                                                                       │
              a screen is opened ─→ move_offer: still on its day? not done,
                                    skipped or eased? its partner there? no holiday?
                    ├ yes → Home's card · the later day's sentence · the week's button
                    └ no  → the call, the lines and the week as if there were none
```

The same batch gave the nightly ranges the other two figures of a finished day
(`body_battery_end`, `stress_avg`): they are read in the brief's line on what the day cost,
not in the metrics table. `brief_check` also looks for the words the app decides by
("floor", "signal", what "the app treats") and for the brief speaking about him by name;
the one repair call puts them right.

**Batch 380 — claims checked before they are made (chat v32, Decisions #486–#487;
live 8 Nov, PR #441, `f45e3dd`; acceptance on Mark's natural answers pending).**
`CHECKED_CLAIM_RULE` has the coach
check a claim about a stretch of days, a phase of his plan or what a session was
against its dated record, say briefly what it checked, and give how Garmin or the
app works a figure out only as general knowledge. The live block gains
`planWeeks` (`services/plan_weeks.py`): the plan's weeks, dated with name and type,
from six weeks back through the week ahead, as compact rows. It is trimmed after
`sleepHistory` and before `recentMornings`, and fetched back with
`get_planned_workouts`, whose rows now carry `planWeek`. A stretch of readings is
checked with `get_daily_metrics`, about two weeks of mornings a lookup, so six
weeks is three lookups in one round. Measured on 2–7 Nov, the block is already at
its 62,500-character budget: `recentActivities`, `latestReviews` and
`sleepHistory` are trimmed on every brief-anchored question, `recentMornings` on
the fullest. Batch 383 (PR #444, Decisions #493–#494, 9 Nov) slimmed it without dropping anything: the chat block is serialised with compact JSON separators; `chat_knowledge_base_section` leaves out the four verbatim knowledge-base nodes (`dataQualityGuardrails`, `sleepProtocol`, `trainingSchedule`, `activeHypotheses`), each a copy of a row already in `sections`; and the raw `learned_context` row is left out of `sections`, because `knowledgeBase.learnedContext` carries the same memories once, as quoted untrusted data. The morning packet, post-session packets and every stored context packet keep `knowledge_base_section` whole. As built the block is 48,096–51,279 characters at the nine question moments and 52,054 / 53,633 today, nothing trimmed. Chat stays v32; the budget stays 62,500. Known residual: the
coach can still describe the session before a morning without checking it (3 of
4 replays of one real question).

```text
Claim about...        Checked against
a stretch of days  →  get_daily_metrics (2 weeks a lookup)
a plan phase       →  planWeeks, or planWeek on a planned-workouts row
a session          →  its own planned / completed record for that date
how Garmin works   →  general knowledge, labelled, or "I don't know"
```

**Batch 345 code cleanup shipped (7 Nov; CR356-03 / AI358-05, PR #440,
`0bd06aa`, Decision #480; parent trial remains open).** Every cut or HRV-floor
question now uses the existing normal model/tool conversation route. Both
source-checked reply paths, their no-model bypass, composed opening and wording
rejection are retired. The later AI358-05 decision supersedes the earlier
retain/retry proposal; there is no replacement special-case reply or extra paid
retry. Source figures remain in the dated read and ask-time chat context,
including `recentMornings`, delivery state and the existing HRV floor history.
The historical 24 Sep question remains a timestamp-selected private evaluation
case; real questions, answers and captures stay in ignored private evidence.

Current conversation map:

```text
Authenticated question
        ↓
Owned read + current source context (with thisMorning, Batch 416)
        ↓
Normal model + profile-scoped tools (two goes, four lookups)
        ↓
Answer check ── a fault ──▶ back to the model once, tools off
        ↓                          ↓
        ◀── the second if it passes, else the first (Craig told)
        ↓
Existing answer guards + correction and promise backstops
        ↓
Persist both turns + provider usage
```

**Batch 416 — one recommendation, and no false all clear (chat v36, Decision #546).**
`thisMorning` (`services/chat_this_morning.py`) puts today's call as Home shows it, the
morning's readings split by his usual range (the brief's own lines) and the move he can still
take in front of every question. `ONE_RECOMMENDATION_RULE` has an opinion open with one
recommendation that follows that call; `ALL_CLEAR_RULE` keeps a clear call apart from clear
readings. `services/chat_answer_check.py` then reads the answer against the same split:
ending on a lookup, a wrong all clear, or a word he must never be shown sends it back once
(`generate_anthropic_text_with_tools(check_answer=…)`), inside the 180 seconds the answer
already had. `generation_usage.answerCheck` records what was found and whether it was put
right; one that was not raises `coach_answer_check_missed`.

**Batch 427 — no reason in his numbers, and a drink's own day (Decision #557).** The same check
sends back an answer that says his numbers give no reason to ease, on a morning the call was
cautious because of a reading, when it names none of the readings that count against him. The
answer used is then put right in code (`put_answer_right`): a drink gets the day he had it, and
a claim still there is taken out. `generation_usage.factCheck` keeps both wordings.

The computed training call and safety floors remain outside the model's
control. The history lookups remain read-only and profile-scoped. The existing
`pass_to_craig` tool attaches the server-held question and a bounded one-line
summary to a tagged Sentry `coach_feedback` alert, at most once per turn (since Batch 378 it
also emails Craig the summary and succeeds only once the mail server accepts it). An
absent DSN or failed alert returns an error instructing the model not to claim
success. If the answer owns an earlier factual error but omitted the tool, the
existing correction backstop invokes that same executor and appends a pass-on
claim only after success. A configured DSN still does **not** prove Craig's
Sentry rule or receipt. On 7 Nov Craig marked the proposed Sentry email/pass-on
delivery requirement redundant (Decision #481) to explore other routes. There
is no replacement yet; AI358-07's delivery outcome and live-answer acceptance
remain open. Existing Sentry error capture, routing and tool text are unchanged;
this decision does not remove or disable the current integration.
The remaining outcomes are planned separately (#482): Batch 378 selects and
proves an alternative coach-concern delivery route; Batch 379 privately reviews
real chat behaviour for Craig's acceptance. Batch 378 is queued. Batch 379's
review finished on 8 Nov. Craig accepted the v31 behaviour that held and kept
dated-claim accuracy, plan-move provenance and the coverage gaps open
(Decisions #483–484), with follow-ups 380–382 queued. None of these implies
build or trial authority, and Batch 345
remains in progress pending reconciliation.
Each assistant turn stores provider counts, estimated Sonnet 5 cost and wait in
`brief_messages.generation_usage` (migration `038`, already deployed).
Chat artifacts remain unfiltered; nothing is withdrawn or regenerated.

Batch 202 (DECISIONS #283) tightens that context contract: generated read packets
store `prompt.version` plus a SHA-256 `prompt.systemHash`, never the full
system prompt body, and anchored chat sanitizes legacy packets the same way
before serializing them. The "since this read" activity delta is keyed to app
ingest time (`Activity.created_at`) while still showing the activity start time;
closed subject-date workouts are labelled as current status, not as a timestamped
change, because `planned_workouts` has no status-change timestamp. Field-level
truncations are named in `omittedForLength`, the character budget is explicitly
best-effort if safe trims cannot fit, and today's ask-time context carries the
effective Garmin weight and VO2max with as-of dates. A workout proposal link in
chat now requires all three gates: Mark's question contains adjustment intent,
today's plan has a live adjustable bike workout, and the model answer includes
the service-stripped proposal marker.

**A chat-agreed change carries its own numbers (Batch 264, DECISIONS #335).**
Those three gates could not bound *what* was claimed, and the affordance under
the claim called the ordinary propose endpoint, which rebuilds the stored plan
row — so an agreed "2 × 10 min of 35s/25s" reached nothing, eight times across
six days. A coach answer now ends with a payload-bearing marker carrying five
numbers — repeats, effort seconds, effort %FTP, recovery seconds, recovery %FTP
— for today's live **editable indoor** bike interval set; cadence is carried
forward from the prescription rather than composed. The service runs them
through the interval editor's own `validate_interval_block` against the live plan
row and stores the result, with what it replaces, in nullable
`brief_messages.proposed_interval_change` (migration `031`). The chat shows that
before and after and confirms it in place; the confirm calls the **existing**
`interval-editor/approve` rail, so propose→approve→push (#29) and Red-never-VO2
are unchanged. The keyword gate on Mark's own words (`_wants_adjustment`) is
retired in favour of a stricter deterministic test — the change must parse,
validate, and differ from what is prescribed. Prompt `coach-chat-v15`;
`brief_chat` is UNFILTERED, so the bump withdraws nothing.

**One coach conversation (Batch 179, PR #208 / squash `94f10b8`, DECISIONS #259).** Until this batch the
schema asserted that a conversation cannot exist without a document —
`brief_messages.analysis_id` was `NOT NULL` — so there was no way to just ask the
coach something, and Sleep (which borrows the morning read) and the
breathwork/strength/walking briefs (not `analyses` rows at all) could not host a
chat. Migration `026` makes the anchor optional, and the rows now *are* one
rolling per-user thread: the read a question came from is a **context seed**, not
a fence, and `origin_kind`/`origin_date` carry the same seed for the surfaces
with no read. `GET|POST /api/v1/coach/messages` serves that thread from a
launcher mounted app-wide in `Layout`; the per-read
`/api/v1/briefs/{id}/messages` surface is unchanged and still lists only that
read's turns, so a brief shows its own exchange while both write into one
conversation. Three consequences are load-bearing: the learning pipeline's joins
to `analyses` became **outer** joins, or every unanchored message would have
dropped out of Batch 151's distillation silently; the turn cap moved from
per-document to per-local-day, because a document no longer bounds the
conversation; and the propose affordance is keyed on **today's real plan state**
(`ChatContext.adjustable_workout_id` — active, unclosed, structured, a bike
session, and not inside a holiday window) rather than on `analysis_type`, so it
appears from any entry point exactly when something is adjustable. The floors,
the grounding and no-plumbing rules, the Batch 175 science lane, propose/confirm
and anti-sycophancy live in one `services/coach_policy.py` registry the
conversation composes from, and the deterministic read prompts are audited
against it rather than rewritten. Decision #29 and Red-never-VO2 are untouched.

**Derived facts carry their basis (Batch 217, PR #247 / squash `ba41918`).**
A fact in the packet now says *how the app reached it*, in a sentence Mark can be
told. The failure was not a missing reason: on 2026-08-20 he asked what the basis
of his 23:15 bedtime target was and the packet **held** the answer — the stored
section's `source`, `batch_5_seed` — while the coach said it would be speculating,
because `NO_PLUMBING_RULE` forbids repeating an internal token to him. A basis
expressed as an enum occupies the slot without being usable, so it is invisible to
a search for missing provenance. `INTERNAL_SOURCE_BASIS` translates a provenance
token to a sentence and `source_basis` returns `None` — omitting the key — for a
value it does not recognise, because `source` is not always a code constant (an
imported plan supplies its own). A `DERIVED_FACTS` registry beside `FLOORS` names
the covered facts, and `facts_missing_basis` treats an internal token in a `basis`
field as missing rather than present. The convention itself pre-existed in four
places (`trainingWeekSoFar.grounding`, Batch 212's `matchedText`/`basis`, Batch
214's `gradeBasis`/`boundarySourceNote`, `chat_context._state_meaning`); Batch 217
names it rather than adding a fifth copy, and applies it to the two facts still
bare — the weekly-mix accounting and the internal `source` tokens. Each
`weeklyMix` bucket carries a sentence naming the week window, the plan-derived
count, that the target is his own week's count rather than a standing quota, and
any skipped session silently excluded from it; `WeeklyMixCard` folds the same
sentences behind a "Where these numbers come from" disclosure. The eleventh floor,
`no_invented_derivation`, closes the other half: where no basis exists the model
invented one — a fabricated Garmin skin-temperature mechanism on 2026-08-14,
repeated the next day as established — and `GROUNDING_RULE` covered inventing
Mark's data but never the app's own reasoning. It is owned by the morning and
post-workout reads, the two surfaces carrying derived deterministic facts, and
composed into the conversation from the registry. Prompts → morning v33,
post-workout v18, chat v9. No migration; the shared schema gains one optional
`basis` string so a pre-217 stored read still parses.

**Conversation dates (Batch 183, PR #214 / squash `7d1d479`).** The shared
`CoachConversation` renderer inserts a local-date separator whenever the ordered
thread crosses a calendar-day boundary and shows a 24-hour local time on every
message. Every mount supplies the user's IANA timezone: the app-wide launcher
uses the authenticated profile, Morning Brief and Home use the daily-loop
timezone, and historical Week uses the profile timezone. The existing
`createdAtUtc` transport and storage, global index/order, and per-read filter are
unchanged. This is a frontend-only presentation change with no API, schema,
query, index, or migration work.

## 5. Data model (sketch — build from real JSON shapes in `~/garmin-spike/out/`)

- `profiles` (display name/role, timezone, lat/long, Garmin user profile pk, Hive home id;
  Garmin secrets stay in environment/secrets and garth token cache for v1). Batch 346
  (migration `039`, shipped via PR #408 / squash `4d05fe4`): nullable `memory_reviewed_through_utc`, when the coach-memory step
  last finished reading the profile; null means its first read is still to come
- `refresh_tokens` (legacy table name retained for migration compatibility;
  SHA-256 hashes of long-lived device tokens and short-lived, single-use
  activation codes, discriminated by `purpose`; no JWT refresh credentials)
- `daily_metrics` (readiness, recovery_time_min, training_status, stress, body_battery, hrv_*, rhr_*, weight_kg, vo2max). **One row per `(user_id, calendar_date, phase)` since Batch 205 / DECISIONS #286**, where `phase` is `morning` (the wake observation the verdict is computed from, written by the wake sync) or `settled` (the closed-day observation, written by the `D-1..D-3` re-sync and both history importers). Before that it was one mutable row per day: `recorded_at_utc` is Garmin's own timestamp on the training-readiness reading, so the next morning's re-fetch of a closed day returned its *final* value and overwrote the record the verdict had been computed from (CI191-02). Read through `services.daily_metric_phase` so a consumer states which observation it means — `morning` for the engine and all retrospective narrative, `settled` for yesterday's whole-day cost and the Garmin freshness check. Stress and Body Battery drain remain running local-day totals that whole-day consumers may read only from coverage-proven settled rows. **Batch 224 / DECISIONS #302 records the one live-morning exception:** a genuinely partial Garmin window may expose Body Battery charge as the overnight recharge accumulated from local midnight to the wake sync, with a readable basis; unknown/complete windows fail closed, and part-day drain stays withheld with a reason instead of being compared with its full-day baseline. Body Battery end at wake remains a point-in-time level. **Batch 225 / DECISIONS #303 records the mirror-image exception:** `vo2max` is resolved through `index_post_activity_by_date`, which prefers the settled row because Garmin writes the number only after a qualifying activity — the wake row holds nothing rather than a partial figure. It falls back to morning (2026-06-21, the first two-phase date, is the one morning row that has ever carried a reading), and every recovery read on the same date is unaffected. Surfaces that need the value before the day's settled row exists use `body_metrics.resolve_effective_vo2max`'s 90-day lookback and must carry its as-of date. A date with no stored morning read falls back to `settled` rather than inventing a wake observation.
- `sleep` (score, qualifier, stage secs, spo2, resp, restless, factors_json)
- `metric_baselines` (persisted trailing-window summary stats for morning analysis, with reliability cutoffs such as pre-11 Jun SpO2/HRV exclusion). Two interchangeable producers, tagged by `source`: the 84-night xlsx import (`source=sleep_history_xlsx`, Batch 4) and — once real history exists — recomputation from stored `daily_metrics` + `sleep` (`source=db_history`, default trailing 84 nights; DECISIONS #88) — reachable both from the manual `src.metric_baselines_backfill` admin runner and, since Batch 228 / DECISIONS #306, from the nightly `baseline-refresh` scheduled job. Before that job existed **nothing refreshed a baseline at all**: `created_at` shows the only four refreshes ever performed were side effects of a human adding a new metric, the longest gap 46 days, and the drift landed on a safety gate (`effective_readiness_floor` is `max(personal_center, 60)`, and a stale median held it a point more permissive than Mark's own history warranted). Freshness is read from `window_end_date`, never from `updated_at` — since Batch 279 that column is the time of the row's last write, not the window the baseline covers. The morning read consumes all baseline rows regardless of source and falls back to the static KB profile bands when the table is empty.
- `activities` (+ `activity_timeseries`: power/hr/cadence/resp/performance_condition/stamina).
  `activity_timeseries` is by far the largest table (~55% of the database's files since its 7 Oct compaction) and the
  only one replayable from an upstream source. **Since 24 Sep 2026 it holds a rolling 90
  days**: the 03:40 UTC `timeseries-retention` job deletes an activity's samples once the
  activity started more than 90 days ago (DECISIONS #315, #349). Deleting does not shrink
  the files; later samples reuse the freed space (it was compacted once with `VACUUM FULL`
  on 7 Oct 2026, 458 → 171 MB, DECISIONS #388). It is the one table whose *row data* every
  backup excludes — restore leaves it empty and `garmin_history_backfill` refills
  it from Garmin (DECISIONS #262). **Since Batch 341 (DECISIONS #460) the nightly archive
  also leaves out the rows of `sleep` and `daily_metrics`, which Garmin can re-supply; Sunday's
  03:00 UTC archive (`coach_full_*`) keeps them.** `activities` stays in every archive because
  analyses, check-ins and post-activity status rows point at it. The egress meter books each
  night's archive at its wire size (its rows as COPY text), summed server-side for the month. Its write path is guarded: the poll rewrites an
  activity's samples only when the stored row count **or** the latest sample timestamp
  differs from the incoming payload, since details are fetched with `maxchart=2000` and a
  long ride returns exactly 2000 points both mid-session and once finished. A payload that
  parses to zero samples never deletes.
- `temperature_readings` (Hive poll; since Batch 387 no copy of Hive's documents is
  kept, so `raw_payload` holds `{}`) · `weather_daily` (daily high/low,
  overnight low/wind, precipitation, sunrise/sunset)
- `fan_state_readings` (overnight fan-control time series, migration `011`, Batch 31): one
  idempotent tick per within-window `run_fan_control` fire — `phase`/`auto_enabled`/`observed_temp_c`/
  `fan_on`/`fan_speed`/`action` (`apply`/`hold`/`no_data`/`auto_off`/`unreachable`/`winddown`) — so the
  `/bedroom` chart (`GET /api/v1/bedroom/overnight`, a pure temp×fan×sleep join) shows what the fan did
  and *explains* gaps. The same overnight summary also carries `warning_minutes` / `critical_minutes` and a
  one-glance `room_verdict` (green/amber/red) derived from the existing 19.5/20.0 °C thresholds, so Home and
  `/bedroom` can badge the night without a new query. The fan decision logic is unchanged; this only adds a
  write + a read (DECISIONS #101 / #104)
- `manual_entries` (BP, subjective, RPE, feel, supplements, food, plus
  adherence captured against the planned-workout version that was actually done; Batch 26 also links
  post-ride subjective check-ins to `activities.id` via nullable `activity_id`; migration `029` adds
  wake-date `sleep_setup_json`, and migration `030` adds explicit prior-night
  `rem_intervention_feedback_json`, where unknown remains distinct from `not_applied`;
  migration `033` adds `symptoms`, the answer to "Any symptoms today?" — `none`, `head_cold`,
  `fever_aches` or `chest_heart`, check-constrained, NULL when he was not asked (Batch 294);
  migration `035` adds `symptoms_answered_at_utc`, when he answered Home's question about a
  symptom his note may name — the only thing that relaxes what the note set, NULL until he
  does, and never moved by saving the check-in (Batch 303))
- `symptom_follow_ups` (migration `036`, Batch 315): his one-tap answer to Home's chest or
  heart follow-up on a morning — `cleared`, `not_seen` or `still_there` — with the report it
  answers (`reported_on`) and its own time; one row per morning, apart from the check-in
  because the follow-up can be answered on a morning he has not checked in. Every column
  but the key is nullable; RLS enabled
- `planned_workouts` (structured intervals; **versioned** — VO2 sessions get revised mid-block) · `plan_blocks` (13-wk 2121: 2 build/1 recovery/wk12 consolidation/wk13 taper). A real hand-authored plan is **ingested from his docs** via `src.plan_import` (pure `build_plan_rows` + idempotent `import_plan`, tagged by `source`, e.g. `plan_no2_import`) reading a reviewed JSON in `apps/api/data/plans/`; it replaces the forward schedule from the plan's Monday start and leaves earlier weeks intact (DECISIONS #102). Import now audits the authored week types against the canonical sequence without blocking: unacknowledged divergences print rider-facing warnings, while a reviewed `periodisation_acknowledgements` entry records who confirmed the exception, when and why so it is not warned again (Batch 265 / DECISIONS #336). The Batch 5 auto-seed remains a placeholder for a stateless user. **Who moved a session (Batch 381, live 9 Nov / DECISIONS #488, #489):** a row `swap_day` re-slots is `source='today_card_swap'` when Mark moved it in the app and `'operator_move'` when Craig did (`services/move_provenance.py`; Craig moves through `python -m src.tools.move_provenance move`, which requires a reason). Why lives on the move's own `workout_moved` audit row (`context_packet.movedBy`, `.reason`, `.swappedPlannedWorkoutId`); the coach's week ahead and planned-sessions lookup carry it as `moveReason`. Nothing schedules by `source`. The 9 Dumbbells A rows Craig moved on 2 Nov (Thu 19 Nov–Thu 14 Jan) were relabelled `operator_move` with his signed-off reason on 9 Nov.
- `workout_delivery_proposals` (approval-gated Zwift delivery snapshots:
  structured IR, intervals.icu payload, deterministic `.ZWO`, status/event id)
- `garmin_workout_deliveries` (outdoor-ride Garmin Connect delivery per slot,
  keyed by user+date: Garmin workout/schedule ids, uploaded payload, IR snapshot,
  status + `last_error` — Batch 78, kept separate from the intervals rail)
- `analyses` (stored Claude outputs and experiment-assignment/evaluation provenance; since
  Batch 302 a `morning` row is stored when the morning is graded, with `output_markdown`
  empty until its brief is written into it, and `raw_response.briefWrittenAtUtc` holds the
  brief's own time) ·
  `experiments` (tracked hypotheses; four standing experiments after Batch 221, with source-owned
  forward nightly observations and immutable weekly REM assignments) · `knowledge_base`
- `conversation_learning_proposals` (migration `021`, Batch 151): user-scoped,
  RLS-enabled pending/accepted/rejected memory candidates with kind, proposed
  statement, source/date/analysis evidence, deduplication fingerprint, and
  explicit reviewer/timestamp. Pending/rejected rows never enter analysis
  packets; acceptance copies the reviewed statement into a new active version
  of `knowledge_base.section='learned_context'`
- `brief_generation_status` (per-`(user, subject_date)` morning-brief generation state — `generating`/`ready`/`failed` + a classified `reason` such as `billing`; migration `020`, Batch 141) surfaced on the daily-loop envelope so a failed generation resolves to a retryable error instead of an endless "Writing your brief" spinner, and a billing-classed failure alerts the operator (DECISIONS #220). Batch 144: a `generating` row orphaned past `settings.brief_generation_stale_after_minutes` (default 12 min) reads as `failed`/`stale` at envelope-serialization time — a read-time derivation off `updated_at`, no writer/migration/scheduler — with a mirrored 12-min client max-wait cap, so a stuck/orphaned generation can never spin forever (DECISIONS #223). Batch 302: a written brief is what makes the day `ready`; for a morning stored without one the row says whether a brief is on its way, and a row that does not describe that morning is read from the morning's own age (DECISIONS #374)
- `improvement_items` (migration `046`, Batch 390, Decision #512): the self-improving loop's private queue. One row
  per finding from any source (alert, unhealthy job, written correction, pass-on, dispute; later the reviewer and
  Mark's suggestions), repeats folded by a fingerprint unique among open rows; codes-only `summary` and `detail`,
  private `words` wiped 90 days after closing (`improvement-items-retention`, 03:55 UTC). Read and filed through the
  token-gated `/api/v1/ops` routes (14-day event and packet reach; 404 until the tokens are set; `docs/runbooks/ops-feed.md`). Migration `047` (Batch 393) adds `shipped_utc` (the first move to `shipped`, which puts it on Mark's What's
  changed page) and `notified_utc` (when he was told); a new proposal never lowers its `failures` count.
- `suggestion_rounds` (migration `048`, Batch 392, Decision #530, live 21 Dec). One version
  per item with owner, unique request key per owner, status, start and decision times, intent and
  private JSON. RLS with no client policy. The existing retention job clears the private JSON of all
  versions ninety days after closure. Only reference IDs, dates, classification and public settings
  reach the ordinary queue. The 14-day limit applies to review events and packets, not queue listing.
- `job_runs` (migration `027`, Batch 195): operator-only invocation evidence
  carrying the cadence window, start/finish, succeeded/skipped/degraded/failed
  status, stable reason and integer counters. It has RLS but no authenticated
  policy, and its independent transaction survives rollback of the job it
  records. Since Batch 387 the daily `job-runs-retention` job (03:45 UTC) keeps
  30 days of it, and each job's newest run however old.
- `post_activity_generation_status` (migration `022`, Batch 159): one
  RLS-enabled row per `(user, activity)`, optionally linked to the completed
  planned workout, carrying subject date, supported post-session analysis type,
  `generating`/`ready`/`failed`, and a classified reason. It is deliberately
  activity-scoped rather than reusing the date-scoped morning-brief table so
  mixed training days cannot overwrite or misreport one another.
- `generation_requests` (migration `024`, Batch 161): durable SHA-256 request
  identities for paid morning/post-session generations, with
  `running`/`completed`/`failed`, a short reclaimable lease, and an optional
  completed `analyses.id`. Artifact-scoped PostgreSQL advisory locks serialize
  same-day/same-activity work before the paid boundary; the request identity
  coalesces identical retries while changed substantive input or prompt versions
  create a new `analyses` row, preserving Decision #219's history contract. Since
  Batch 302 the morning's claim covers only its brief: the row is graded and stored
  first, under the same artifact scope, and the claim is the stored morning's own
  identity. The check-in's symptom answer is part of that identity.

Seed `sleep`/`daily_metrics` with his **84-night backfill** (`12 Weeks Sleep Data` xlsx, 24 Mar–15 Jun; trust all cols except Duration).

Phase 1 Batch 1 implements this as additive migration `002`: the inherited
`profiles` table remains the private auth/user table, with Garmin Coach metadata
added to it, and the v1 domain tables live beside it. Data-shape evidence is in
`docs/v1-data-shape-audit.md`.

## 6. Roadmap

- [x] **Batch 373 — Deletion residue shipped** (PR #437, squash `e465ba5`, Decision #475): retired progression module removed; weekly mix uses explicit actions only; modern missing-engine packets log; nullable JSONB class guard. Daily-loop origin computation/shared field removed; API constant-null compatibility field retained on Craig's go until installed apps update. Prompts unchanged. Full local/CI gates and exact-SHA production/read-only smoke verified.

**v1 — daily loop:** 3 syncs + 84-night backfill; store plans (ingested from his docs) + per-day override; morning + post-workout analysis; manual check-in; adherence ("did he do it?"); evening nudges; data-quality guardian; thermal monitoring.

**v2 — the coach:** **Zwift workout delivery** (via intervals.icu) + **executable coaching** — on an Amber morning or a week-restructure, regenerate the adjusted workout and (on approval) push it straight to his trainer, so coaching is *acted on*, not just advised; dynamic weekly restructuring (never stack VO2+Sweet-Spot; defer on fatigue); holiday pause/resume (holiday=recovery-week-equiv; pre-holiday Build1→Build2 on return, Build2→repeat Build1); app-generated 13-wk blocks (refine-then-lock, conversational; Rønnestad 30/15 in the VO2 progression toolkit); real-time evening thermal alerts; early-warning drift alerts; driver/correlation analysis; experiment tracker; FTP-drift detection. `.ZWO` export as no-dependency fallback.

**v3 — long game:** strength watching-brief; hypothesis tracking; weekly/monthly deep reviews; year-on-year/seasonal; auto-generated handover-doc export.

**Conversational learning (shipped 2026-07-25; integrity hardening shipped in Batch 162; cap/decay in Batch 169; observed-data honesty in Batch 181):** distil durable facts / preferences / recurring themes out of Mark's conversations with the coach (follow-up chat, check-in + post-workout notes, corrections) into the persistent knowledge base — so the "living handover doc" grows from dialogue without becoming an unbounded prompt tail. **Extract-and-confirm, never a verdict lever:** Green/Amber/Red stay data-grounded (#133/#135, Red-never-VO2). Batch 150 shipped the post-workout chat signal; Batch 151 shipped the explicit Coach-memory trigger, strict typed extraction, deterministic durable/transient + sycophancy/data-quality filtering, RLS-backed pending proposals, and confirmed-only `learned_context` versioning in PR #180 (`071992e`; DECISIONS #228/#231). Batch 162 shipped exact-wording confirmation, current cited-evidence revalidation, structurally untrusted quoted data, and one fixed instruction/data boundary across every learned-context prompt consumer in PR #192 (`3a58debe`; DECISIONS #243). Batch 169 adds read-time memory bounds: `learnedContext` emits only the latest 12 eligible confirmed items, dated items older than 365 days decay out of the prompt, undated legacy items sort oldest and survive only when the cap has room, and `recentCorrections` feeds only the latest five rows from the last 45 days. Corrections remain context to weigh, never instructions. Batch 181 supersedes #250's over-broad measurement-defence wording only for an explicit own-device observation: the coach calls the stored number what the app recorded, defers to what Mark says his device displayed, and surfaces the mismatch as a data-quality problem; the correction still cannot rewrite stored objective data, completed-workout/plan state, the deterministic verdict, thresholds, data-quality rules, or executable safety gates.
## 7. Phase 0 status (live state in `STATUS.md`)

- [x] Repo seeded from WC2026 infra + cross-tool structure
- [x] **Phase 0a** — football domain stripped; clean auth skeleton (`@coach/shared`)
- [x] **Phase 0b** — provision Supabase + Railway + Vercel + GitHub
- [x] Deployable skeleton: auth + empty dashboard live
- [x] **Phase 1 Batch 1** — data model + profile seed shipped
- [x] **Phase 1 Batch 2** — Garmin sync foundation shipped
- [x] **Phase 1 Batch 3** — Hive + weather syncs shipped
- [x] **Phase 1 Batch 4** — 84-night backfill + baselines shipped
- [x] **Phase 1 Batch 5** — training plan + knowledge base shipped
- [x] **Phase 1 Batch 6** — morning analysis engine shipped
- [x] **Phase 1 Batch 7** — daily app loop surfaces shipped
- [x] **Phase 1 Batch 8** — post-workout analysis shipped
- [x] **Phase 1 Batch 9** — nudges + thermal monitoring shipped
- [x] **Phase 1 Batch 10** — v1 hardening + release polish shipped
- [x] **Phase 2 Batch 11** — Phase 1 debt clean-up shipped (player→user rename, migration 006, dead email service, ForgotPin, score-input JSDoc)
- [x] **Phase 2 Batch 12** — Zwift delivery rail shipped (intervals.icu push + `.ZWO` fallback, propose→approve→push, migration 007; Garmin `GARMIN_TOKENSTORE_B64` auth + Anthropic fail-closed validator). Production daily-loop *data* gate (non-null daily metrics/sleep/morning analysis) deferred to Batch 18 — prod has no Garmin daily-metrics/sleep sync yet (DECISIONS #57)
- [x] **Phase 2 Batch 13** — executable coaching (closed loop): an Amber morning verdict deterministically regenerates today's bike workout (75% duration, drop a zone, no HIT — `adjust_ir_for_verdict`) into an approval-gated proposal; Red can never emit VO2; approved proposals now push same-day (Batch 25 supersedes the original couple-days-ahead default); the week-ahead + propose→approve→push surface is the `/delivery` PWA page, with Home adding same-day approve/override/send; every proposal/push is audited in `analyses` (DECISIONS #61-62/#91). No new migration
- [x] **Phase 2 Batch 18** — production daily-loop data sync shipped (06:30 job now syncs Garmin daily metrics/sleep before morning analysis; Hive uses refresh-token auth and honest freshness gating; strict production smoke green on commit `707850d`)
- [x] **Phase 2 Batch 14** — dynamic weekly restructuring shipped: deterministic permutation engine keeps VO2 and Sweet-Spot off the same/adjacent days and defers hard sessions on a fatigue signal (readiness/HRV/verdict-trend); restructures version `planned_workouts`, audit in `analyses` (`weekly_restructure`), and reach Zwift only on approval via `GET/POST /api/v1/restructure/*` (human-triggered, not a scheduler job); VO2 progression incl. Rønnestad 30/15 centralized in `services/vo2_progression.py` (DECISIONS #63-65). No new migration
- [x] **Phase 2 Batch 15** — holiday pause/resume shipped: holidays treated as recovery-week equivalents; in-window workouts versioned as `status='skipped'`, `source='holiday_pause'`; on return, 2121 block continuation: Build1→Build2 (week S+1), Build2→repeat Build1 (week S-1); windows stored as JSONB in `knowledge_base` at `section='holiday_windows'`; frontend Holiday tab + `HolidayPage.tsx` with pause/resume UI (DECISIONS #66-68). No new migration
- [x] **Phase 2 Batch 16** — app-generated 13-week blocks shipped: deterministic generator (`services/block_generator.py`) emits a structured 13-week 2121 block from profile/FTP, reusing the shared block templates + Batch 14 VO2 toolkit (generated VO2 days carry 30/15); refine-then-lock workflow stored as JSONB in `knowledge_base` at `section='generated_block'` (versioned per generate/refine/lock); `lock` versions `plan_blocks` + active `planned_workouts` so the block feeds the daily loop and the Zwift rail on approval; `GET/POST /api/v1/block-generator/*` + `/builder` PWA tab (DECISIONS #69). No new migration
- [x] **Phase 2 Batch 17** — monitoring + insight shipped: deterministic FTP-drift detection (ride efficiency trend + evidence window), early-warning drift alerts (HRV/sleep/readiness slope, fires on ≥2 degrading trends before a Red), and driver/correlation analysis (Pearson movers of sleep/recovery over 84-night+ history) in `services/insights.py`, surfaced read-only via `GET /api/v1/insights/*` and audited to `analyses` on `POST /api/v1/insights/run`; experiment tracker (`services/experiment_tracker.py`) manages the standing hypotheses (collagen, recovery-week disruption, 04:00 waking) in the existing `experiments` table with a validated lifecycle + `analyses` audit, via `GET/POST /api/v1/experiments/*` (DECISIONS #71-72). No new migration
- [x] **Batch 219 — Nightly environment signals shipped** — the wake-date check-in records bedding, windows, blind position and pre-cool start as one structured setup; migration `029` persists it plus nightly circular-mean wind direction and mean relative humidity. The deterministic insight engine now sees humidity and bedroom mean/min/max temperature and computes REM/awake-minute outcomes; circular direction is stored for the longitudinal analyst rather than misused as a scalar Pearson input. Shipped via PR #249 / squash `2496db2` plus exact-north normalization PR #250 / squash `2c0b3d7`, with final PostgreSQL CI 1287 passed and exact-SHA production schema/reducer verification (DECISIONS #297).
- [x] **Batch 220 — Monthly longitudinal analyst shipped** — a deterministic 427-night columnar evidence packet enters Anthropic's Message Batch API on a monthly paid identity, returns locally revalidated schema-constrained findings, persists a durable analysis lifecycle, and idempotently appends the temperature result to the standing early-waking experiment. Coverage policy forces the current zero-setup result to inconclusive; a distinct subscribed operator is required before paid submission. Shipped via PR #251 / squash `9cdf7f7` plus production-gate rollback fix PR #252 / squash `c0f9451`, with final PostgreSQL CI 1306 passed and exact-SHA production fail-closed verification (DECISIONS #298).
- [x] **Batch 221 — Experiment observation loop shipped** — migration `030` records explicit REM-action application; immutable weekly assignments preserve stable IDs and exact shown copy; all four standing experiments receive idempotent source-owned nightly observations; and the morning packet carries a current read-only evaluation without changing the human-gated terminal status. Daily Loop/check-in join issued prior-night actions across the Monday boundary, and the conservative REM comparison keeps unknown separate from `not_applied`. Shipped via PR #253 / squash `f976d13`, with final PostgreSQL CI 1315 passed and exact-SHA production schema/rollback verification (DECISIONS #299).
- [x] **Batch 222 — Honest check-in freshness shipped** — the off-request morning check-in syncs idempotent Garmin/weather inputs before generation and refuses a read without a current morning `DailyMetric` (plus `Sleep` before the 11:00 backstop). Wake polling now terminates on those persisted inputs rather than an `Analysis`; low-cardinality packet-completeness provenance creates a new paid-request identity when an empty packet becomes complete, while preserving the old read as history. Home and Sleep expose the same proven readiness. Shipped via PR #254 / squash `4292339`, with final PostgreSQL CI 1322 passed and exact-SHA deployed-container boundary verification (DECISIONS #300).
- [x] **Batch 223 — Working-step bike classification shipped** — the freeform structured-bike builder classifies purpose from sustained interval work, so hotter warm-up/cool-down ramps cannot distort the weekly mix. Supra-threshold efforts up to 20 seconds are visible neuromuscular primers rather than phantom VO2 sessions; all-step Red safety remains independent and unchanged. Shipped via PR #255 / squash `0427bb7`, with final PostgreSQL CI 1328 passed and exact-SHA deployed-classifier verification (DECISIONS #301).
- [x] **Batch 224 — Live-morning Body Battery semantics shipped** — a strict settled-row query preserves complete-day charge/drain, while the absence of that row admits charge only from a proven partial morning window and names its midnight-to-sync basis. Part-day drain stays null and its explanation replaces the full-day range/status; unknown charge coverage fails closed with a reason. Point-in-time Body Battery end and coverage-gated stress/whole-day cost stay unchanged. Shipped via PR #256 / squash `711055a`, with final PostgreSQL CI 1330 passed, Chromium mobile/desktop verification, exact-SHA Railway/Vercel production, and read-only deployed-code boundary smoke (DECISIONS #302).
- [x] **Batch 225 — VO2 max reads the row that can hold it shipped** — Garmin recomputes VO2 max after a qualifying activity, so the wake row is structurally empty for that one field and the morning-preferred collapse reported `sampleCount: 0` for every month since two-phase writes began on 2026-06-21. A new field-level phase exception (`index_post_activity_by_date`) prefers the settled row and falls back to morning, restoring the trend series and the year-on-year window; `ageComparison` regains the VO2 max row the frontend has always had a code path for, and `dailyMetrics` carries the resolved reading with its as-of date. Recovery reads stay on the wake row and `garmin_sync` is unchanged. Shipped via PR #257 / squash `1217ec0`, with final PostgreSQL CI 1340 passed, exact-SHA Railway/Vercel production, read-only deployed-code smoke, and the stored monthly trend narrative regenerated (DECISIONS #303).
- [x] **Batch 226 — The closed day's cost meets its baseline shipped** — `yesterdayLoad.wholeDayCost` now carries `baselines`: the median, quartiles, delta and sample count for each finished-day figure, read from the stored `metric_baselines` rows through a `_baseline_comparison` frame shared with the metrics table. The morning table cannot make this comparison — it renders from a packet built at wake, before the subject date's settled row exists — so Batch 224's part-day withhold is unchanged and this is the one surface where a *finished* day can be compared. A figure with no stored baseline says so (production has none for stress or end-of-day level) and a figure with no value emits no entry at all; morning prompt v36 requires the compared form to replace the bare figure rather than sit beside it. Shipped via PR #258 / squash `bda7b7d`, with final PostgreSQL CI 1345 passed and exact-SHA read-only deployed-code verification (DECISIONS #304).
- [x] **Batch 227 — REM judged against Mark before a population shipped** — REM joins `BASELINE_SPECS` and the trends `METRICS` registry, so it finally has the median/quartile treatment every other tracked metric has plus a month-over-month series. One shared `age_norms.rem_sleep_pct` replaces two call sites that disagreed (16.41% vs 15.55% for the same night), named by `REM_PCT_BASIS` where it is surfaced and keeping Batch 61's measured-sleep denominator so the four stage bands stay calibrated. Morning prompt v37 and trends prompt v6 require REM to be read against his own median and quartiles before the age band, with a night above his own upper quartile described as a good night even when it sits below the band floor. Shipped via PR #259 / squash `2119baf`, with final PostgreSQL CI 1355 passed, the required `metric_baselines` backfill run, and exact-SHA deployed-code verification (DECISIONS #305).
- [x] **Batch 228 — A baseline nothing refreshes is one that slowly stops describing him shipped** — a `baseline-refresh` job at 02:30 Europe/London rebuilds every active profile's `metric_baselines` from stored history, registered in all three places the codebase requires (`create_scheduler`, `run_scheduled.JOBS`, `job_runs._LOCAL_DAILY_JOBS`) so its run history buckets as a local day rather than an hour. `run_evening_monitoring_alerts` gains an operator-only staleness detector — a structured `operator alert`, deliberately not one of Mark's stale-source pushes — firing once a profile's baselines trail its stored sleep history by four nights or more, a threshold taken from the five-day drift that actually moved his readiness median 59.0 → 61.0. `updated_at` is left alone and freshness derives from `window_end_date`. The slot is 02:30 Europe/London, corrected at `/batch-start` from the authored 03:30 whose stated reasons were false on both halves: it is now strictly before `wake_detection.WINDOW_START` and before the 03:00 UTC backup year-round. Shipped via PR #260 / squash `bfd2599`, with all sixteen PR checks green, PostgreSQL CI 1370 passed / 0 skipped, exact-SHA Railway/Vercel production and a read-only deployed-container smoke; the first scheduled run is 02:30 on 2026-08-27 (DECISIONS #306).
- [x] **Batch 230 — Every figure on the morning brief reconciles from what it shows** — REM's population frame now travels on its own baseline row as `ageFrame`, computed from the same `sleepRows` entry `SleepStageAgeTable` renders, because that table exists only on `/sleep` and on the brief and Home REM was the one age-normed metric shown with no band at all. `rem_sleep_pct` joins the trends packet's `personalBaselines` — it was absent while the prompt instructed the model to read REM against it, which is why the v6 narrative invented an anchor for REM alone while quoting readiness, RHR and HRV correctly — and `remAgeBand` travels with it so the rule requiring the band is not itself pointing at a missing number. One `REM_FRAMING_RULE` constant is embedded verbatim by both the morning and trends prompts, pinned by a test, because the defect class is two surfaces free to word one rule their own way; the morning-only `SLEEP_STAGE_MINUTES_RULE` makes minutes lead, since 48 minutes is the one REM figure that reconciles with Mark's watch. The stage denominator is named once for the group (`sleepStagePctBasis`) and is unchanged, pinned by a regression. The Body Battery drain row is repointed at the last finished day, quoting the figure `_yesterday_load_packet` already computes, with Batch 224's part-day withhold intact for the case it was written for; and `MetricComparisonTable`'s invisible 3% tolerance stops claiming membership of a printed range, naming the near-miss while the magnitude keeps measuring from the printed quartile. Shipped via PR #261 / squash `4c52106` with PostgreSQL CI **1381 passed / 0 skipped**, plus follow-up PR #262 / squash `aa5703c` closing a leak in this batch's own delivery — the first v7 generation printed a packet field name in Mark's prose, so both prompts now forbid it. Prompts land at morning v39 and trends month/season v8; both trend narratives were regenerated at closeout after the real `latest_narrative` lookup returned null for both buckets (DECISIONS #307).
- [x] **Batch 231 — The lever follows the data shipped** — chronic flags now read their own correlation outcome, and driver selection requires actionable/antecedent classification, unfavourable direction, n≥20 and |r|≥0.15; concurrent or unmitigable drivers cannot become levers. Correlations carry confidence and confounds, and the prompt forbids causal or “strongest lever” overclaiming. `daytime_stress_avg` became day−1 `prev_day_stress_avg`. Deterministic human-written `standing_habits` suppresses already-kept REM interventions before rotation, and historical assignments store the library total. Shipped via PR #263 / squash `c17cd4c`, PostgreSQL CI 1,411/0, exact-SHA production, and a read-only real-packet smoke that selected `bedroom_warning_minutes` at r=−0.2388 on n=64; production habit v2 suppresses `alcohol_free_evenings` (DECISIONS #308).
- [x] **Batch 234 — The client hung up on an answer Anthropic had already billed shipped** (PR #264, squash `98280e7`, DECISIONS #309): `generate_anthropic_text`'s flat `httpx.AsyncClient(timeout=60.0)` becomes per-phase budgets — `read` derived from `anthropic_max_tokens` at a slow ~15 tok/s (300s, env-tunable via `ANTHROPIC_READ_TIMEOUT_SECONDS`) with `connect`/`write`/`pool` held at 10s/30s/10s so a genuinely unreachable API still fails fast instead of hanging for the full read budget. Closes the 2026-08-30 morning outage in which seven attempts between 08:59 and 09:23 died on `httpx.ReadTimeout` against a call that measures 75.1s (139s on regeneration) and succeeds with `end_turn` every time — Anthropic had generated and billed work the client then discarded. Covers all eight `generate_anthropic_text` callers; `anthropic_batch.py`'s control-plane clients are deliberately unchanged, because a long read budget on submit/poll/retrieve would hide a stuck poll. The read budget is now derived from `anthropic_max_tokens`, which couples it to Batch 233, and 300s now exceeds the 120s `statement_timeout` and 180s `LEASE_DURATION`, which is Batch 232's problem to reconcile. No migration. Production smoke verified merge SHA `98280e7` on Railway + Vercel same-origin health, web `/`, auth-gated `GET /api/v1/daily-loop` 401 direct and via Vercel, plus an in-container probe confirming `read=300.0` and `connect/write/pool=10/30/10`.
- [x] **Batch 232 — A generation that runs for minutes cannot hold the door shut behind it shipped** (PR #265, squash `6d6f18a`, DECISIONS #310): `claim_generation_request` and `ReviewService.run` take `pg_try_advisory_xact_lock`, so a caller that cannot have an artifact scope is refused in milliseconds instead of parked on the lock for the length of somebody else's paid call. Postgres logged **fifteen** waits on the single key for `morning:<mark>:2026-08-30` — eight acquired after 40.4s to 117.6s, **seven killed by the 120s `statement_timeout`** — and Supavisor refused clients eight times in the same window at `pool_size: 15`, because each queued attempt holds a session-mode slot for its whole wait. `GenerationRequestInProgress` is now a deferral rather than a failure at all three call sites that used to record one, so a losing attempt can no longer replace a brief the winner is writing with a retryable failure card. The generation lease is derived from `anthropic_read_timeout_seconds` (300 + 120 = 420s) and `validate_timeout_ordering()` fails startup unless the lease outlives both the paid call and the statement timeout while expiring before Batch 144's 720s stale-after guard. `db_pool_size + db_max_overflow` is validated against the pooler budget rather than hardcoded at 10 + 10 against a 15-client ceiling, and `database.py`'s pooler-mode comment now names the port production actually uses. Transaction mode (6543) rejected and recorded. No migration and no prompt-version bump. All 16 PR checks green, PostgreSQL CI **1424 passed / 0 skipped**; production verified on the merge SHA with a deployed-container smoke in which a contended scope was **refused in 274.9 ms with a 409** and `generation_requests` stayed at 87 rows.
- [x] **Batch 235 — A history window loads the columns it reads, not the row it lives in shipped** (PR #266, squash `bea078a`, DECISIONS #311): the 2026-08-30 Supabase Shared Pooler egress incident — **34.784 GB against a 5 GB cap (696%)**, org-wide restrictions on — traced to `select(Model)` over a history window. JSONB is stored TOAST-compressed but **sent uncompressed**, so a `sleep` row is 12,670 bytes on disk and **105,550 on the wire** and a `temperature_readings` row 1,314 / **2,308**; the 120-night driver read moved ~12.8 MB to compute a Pearson coefficient over a dozen typed floats, and the bedroom rollup moved the entire 6,684-row temperature table to average a column of temperatures. New leaf `services/bulk_history_reads.py` supplies three loader options across 15 call sites in 11 files: `without_sleep_raw_payload()` **defers** one column so callers keep real `Sleep` objects and no arithmetic moves, while `temperature_series_columns()` / `fan_series_columns()` **project**, all with `raiseload=True` so an unforeseen reader raises immediately instead of emitting a lazy SELECT that fails as `MissingGreenlet` far from the cause. Ranking `pg_stat_statements` by **bytes rather than rows** put `sleep` (39.5 GB) ahead of the temperature query the investigation opened on (17.7 GB) — a 45× row-width difference that rows-per-call hid — so the fix generalised rather than closing the reported symptom. `daily_metrics.raw_payload` (~538 MB/day) is a **deliberate exclusion pinned by a test**: `daily_metric_coverage` reads it and `morning_analysis` reads it in the same session that builds the chronic-pattern window, so the identity map would hand the deferred object to the later reader. Batch 204's `EgressBudgetMiddleware` reported **14.8 MB** for the same day because it counts HTTP *responses* and these bytes travel pooler→app — recorded, not fixed here. No migration, no prompt-version bump, no packet/verdict/plan/provider/auth/frontend change; PostgreSQL CI **1439 passed / 0 skipped**, and the regression tests are sabotage-verified (13 of 15 fail when the loader options are neutered). **Revised by Batch 280:** the `daily_metrics` exclusion's identity-map premise was wrong — on SQLAlchemy 2.0.51 a later whole-row query fills a deferred column — and the coverage path no longer reads the document at all.
- [x] **Batch 280 — Coverage reads ten projected facts, not the provider document shipped** (PR #311, squash `65b9005`, DECISIONS #346): `daily_metric_coverage` decides from `COVERAGE_FACTS` (nine keys + one truthiness boolean) held in a `CoverageSource`; `daily_aggregate_coverage` refuses a document. `bulk_history_reads.select_day_aggregates()` projects the running totals and facts server-side, reading the TOASTed document **once per row** (LATERAL + `OFFSET 0`: 35–78 ms for 550 rows, against 943 ms for the naive per-fact form). The review rollup, 120-night driver window and nightly baseline rebuild defer the document (`without_daily_metric_raw_payload`); the morning settled-row and closed-day-cost lookups are projections. Production before/after byte-identical; 550/550 rows agree. **Left:** `trends._rows` (every stored row, every chat turn), `longitudinal`, `chronic_patterns`, `early_warning` still ship the document — most of the bytes, and now free to move.
- [x] **Batch 281 — Activity loaders leave the Garmin summary behind shipped** (PR #312, squash `9a75138`, DECISIONS #347): `bulk_history_reads.without_activity_raw_summary()` defers `activities.raw_summary` (~4.6 KB a row) with `raiseload` on 23 loaders, ranked by rows returned — the 120-night driver read and the walking/breathwork/strength windows were 1.55M of 1.65M rows. Three loaders keep the whole row because their objects reach a summary reader: `PostWorkoutAnalysisService.pending_ride_activities` and `DailyLoopService._activity` (the check-in route's `session.get` hands that identity to the ride read, which grades intervals on `activitySplits.lapDTOs`), and `GarminSyncService.sync_activities` (splits carry-forward). A static test classifies every `select(Activity)`; `post_workout_analysis` unchanged. Production before/after byte-identical across 23 entry points.
- [x] **Batch 279 — `updated_at` means one thing on every table shipped** (PR #314, squash `0904f4b`, DECISIONS #348): `models.base.updated_at_column` defines it once — the application's clock at the row's last write — for the 17 `UpdatedAtMixin` classes and `NotificationPreferences`; stamped on insert in the same flush as `created_at` and on every UPDATE SQLAlchemy emits unless the statement sets it (the lease and generation-status writers still win). No DDL and no migration — `onupdate` lives in the UPDATE statement — and no backfill. Direct SQL does not advance it except on `profiles` (migration-001 trigger). The eight readers were audited first: no live defect; five latent reads on tables that never advanced now read a real write time.
- [x] **Batch 283 — A profile receives Garmin data only from the account it names shipped** (PR #317, squash `c23d2ff`, DECISIONS #350): Garmin ingestion is bound to `Profile.garmin_user_profile_pk`. `services/garmin_identity.py` reads the owning account from the ids Garmin writes into its own documents (`userProfilePK`/`userProfilePk`/`userProfileId`/`userId`/`ownerId`), so the check costs no Garmin call; `GarminSyncService.sync_daily`/`sync_activities` refuse an unbound profile or a foreign document before the first write, and the wake check, morning sync, hourly activity poll and history backfill skip an unbound profile before fetching (`garmin_unbound`/`garmin_identity_mismatch` counters; a mismatch degrades the run). A document with no id is not refused. Workout delivery, the Hive poll and the Dreo fan still act on one global login for every profile — recorded, not built.
- [x] **Batch 290 — A holiday ends by itself, and Resume never rewrites the plan shipped** (PR #320, squash `a087daa`, DECISIONS #351): `HolidayWindow.is_active_on(day)` — a holiday runs only until its end date, in Mark's timezone, and the date-free `is_active` is gone. Resume means back early: the window is shortened to the day before he returns (or removed if it had not started) and the sessions the pause skipped from that day are restored; Batch 15's template regeneration is removed because every live session is his own plan. The week organiser now marks every day any holiday covered. `ResumeData` keeps its deprecated fields for deploy-order safety.
- [x] **Batch 288 — A usual heart rate is not a high one shipped** (PR #322, squash `c5e9d0a`, DECISIONS #352): new pure `services/strength_heart_rate.py` gives the post-strength packet `heartRateReview.usualRange` — the lowest to the highest of his last 10 sessions of the same workout (same name, ignoring whitespace and case) within 12 weeks, needing at least 5 — and classifies today's average and peak as `within_usual` / `above_usual` / `below_usual` / `no_usual_range` / `no_reading`, with `bpmOutsideUsual`. The prompt (`post-strength-analysis-v7`, SELF_HEAL) describes heart rate only through that classification; resting HR and `avgAboveRestingBpm` left the packet, and with them its whole-row `daily_metrics` read. Rule chosen by replaying all 136 stored strength sessions; 22–24 Sep replay as within usual on production. Known limit: a wrist spike widens a peak range until it ages out (the dumbbell range is 90–146 until 10 Aug's spike leaves it).
- [x] **Batch 289 — The coach sees the session the morning left shipped** (PR #323, squash `54c9005`, DECISIONS #353): the chat block gains `recentMornings` (`services/recent_mornings.py`) — for today and the six days before it, each session as planned, what the morning did to it (`unchanged` / `adjusted` with the cut's own figures / `no_bike_advised`), whether the cut reached his device (`approved_and_uploaded` / `offered_not_approved` / `not_offered`, read from the `workout_proposed`/`workout_pushed` audits) and the rules that fired, in the app's words. The morning packets (~65k characters each) are projected, never loaded whole (`bulk_history_reads.select_morning_calls()`, Batch 280's read-once `LATERAL`), and both reads stop at the question's time. Chat prompt `coach-chat-v16` names the section and adds `RECORD_CONTRADICTION_RULE` (the record decides when Mark and the record disagree); the block budget moves 55,000 → 60,000 characters (ordinary blocks 50,757–51,167; 24 Sep replayed 55,502 untrimmed). Found, not built: the delivery rail still proposes an eased ride on a `requiresBikeRest` morning.
- [x] **Batch 285 — The four windows that still shipped the daily document leave it behind shipped** (PR #326, squash `d42004a`, DECISIONS #354): `trends._rows` (every stored row, on every coach question and Trends page), `LongitudinalAnalysisService.assemble_nights`, `ChronicPatternSuggestionService.suggestions` and `InsightsService.early_warning` defer `daily_metrics.raw_payload` (`without_daily_metric_raw_payload()`); none reads it. Measured first over 49 h: the two payload-carrying shapes were returning ~5,400 and ~880 rows a day (~220 MB and ~36 MB of document). Production before/after byte-identical over trends, 460 longitudinal nights and 21 mornings of chronic and early-warning; 45 statements, 45 → 0 shipping the document. The two readers that need the document (the morning wake row, the coach's view of today) keep their own whole-row queries, pinned by a test. Left: longitudinal's prior-day stress and Body Battery drained read without the coverage gate; single-row whole reads.
- [x] **Batch 287 — Railway's configuration in code: applied, `railway.toml` removed** (PR #327, squash `b0930ec`, DECISIONS #355; apply 27 Sep; PR #338, squash `fbf4b67`, DECISIONS #364): `.railway/railway.ts` (imported with `railway config pull`, variables `preserve()`) states the `DOCKERFILE` builder on `api`, `weekly-review` and `trend-narratives`, and on `api` the `/api/v1/health` check (300 s), `ON_FAILURE` × 3 and `sleepApplication: false`. It is one whole-project definition, so a resource it omits can be deleted by an apply; every plan's "to destroy" must be 0. Railway reads it only on `railway config apply`; since 27 Sep the services' own settings are authoritative and no `railway.toml` exists. Planning needs Node 22.6+ and the SDK pinned in `.railway/package.json`; every plan re-proposes `api`'s default-valued `restartPolicyType` and `sleepApplication` (see `.railway/README.md`).
- [x] **Batch 309 — The web builds on Node 24 shipped** (PR #346, squash `8e0dafd`, DECISIONS #369): Vercel discontinued Node 20.x on 1 Oct and refused every build, production included. The root `engines.node` (`24.x`), `.nvmrc` and CI's three Node jobs move together, so CI builds what Vercel builds, and `test_batch_309_node_pins.py` keeps them on one major. `engines.node` overrides the Vercel project's own Node setting, which still reads 20.x (moving it is a hosting change, Craig's). The Node 24 build is byte-identical to the Node 20 one; production serves it and its service worker activates.
- [x] **Batch 325 — The storage meter counts what Supabase counts shipped** (PR #370, squash `c3b93a9`, DECISIONS #388): the `egress-budget` job stages its storage alert on `all_databases_bytes`, `pg_database_size` summed over every database. That is Supabase's documented measure for the free plan's 500 MB read-only limit, about 15 MB above this database alone because of the template databases. `database_bytes` is kept beside it. A one-off `VACUUM FULL` on `activity_timeseries` the same day took the database from 458.1 to 171.0 MB.
- [x] **Batch 326 — The app says when rides stop reaching Zwift shipped** (PR #373, squash `c759ece`, DECISIONS #390): intervals.icu pauses a free account 90 days after its last website login (the app's API key does not count), which silently stops the Zwift upload. The `intervals-rail` job (07:05/13:05/19:05 London) reads the athlete record and its connections and classes the rail ok / login due / paused / unlinked / unknown; the day carries it as `zwiftRail`, Home says "Already in Zwift" only when it is ok or merely due, and the `delivery_rail` admin alert tells Craig first. No migration.
- [x] **Batch 312 — A slow Garmin no longer freezes the app shipped** (PR #365, squash `7ec7c8d`, DECISIONS #384): every Garmin and Hive call is synchronous and ran on the event loop through `retry_sync`, so while one ran no request and no other job did (minutes on 27 Sep, when a 15-minute job was skipped as missed). `retry_sync` now runs each attempt in a worker thread (`asyncio.to_thread`), moving the activity poll, the wake check, the morning input sync and the Hive poll at once; the waits between attempts stay on the loop. `services/serialised_calls.one_at_a_time` holds a process-wide re-entrant lock for every Garmin client call (`GARMIN_CALLS`, workout delivery included) and every Hive call (`HIVE_CALLS`), since the blocked loop had kept them apart by accident. Before each Garmin, Hive or weather fetch the job ends its transaction (`session_recovery.release_connection`, a commit with nothing pending), so no pooled connection waits on a fetch; the activity poll commits per profile. Our 3 attempts around `garminconnect`'s 4 stay nested. Not covered: web-push sends and Claude calls inside a transaction (Batch 210). No migration, prompt change or spend.

- [x] **Batch 233 — Sonnet 5 thinks by default, and the brief had no room for it shipped** (PR #267, squash `0fec201`, DECISIONS #312): the analysis engine moves to `claude-sonnet-5` with adaptive thinking at `medium` effort. **The swap is not one value.** Sonnet 4.6 with no `thinking` field ran thinking-off; Sonnet 5 with the *same omission* runs adaptive at the default `high`, so sending exactly what a bare `ANTHROPIC_MODEL` change sends produced **9,236 output tokens against the 4,096 ceiling** — a hard `max_tokens` failure showing Mark the Batch 141 failure card on the first morning, not degraded prose. The ledger row expected the break to come from the tokenizer (~30% more tokens, measured **1.305–1.343×** on this app's prose) but that pointed at the wrong variable: Sonnet 5 writes a **shorter** brief, so prose *fell* to ~1,547 tokens while thinking took 14,610. `anthropic_max_tokens` 4096 → **24576**, sized for `high` though `medium` ships, so effort stays an independent dial; `brief_chat`'s hardcoded 1024 and `conversation_learning`'s 1800 — both below what a Sonnet 5 brief alone occupies, and unreachable by any env var — become settings; a settings validator rejects an unknown thinking mode or effort at construction rather than as a 400 on Mark's brief; `thinking_tokens` is logged so a large `output_tokens` can be told apart from a longer brief. A **ninth** generation path was found: `longitudinal_analysis` already owned an `output_config`, so `effort` merges beside `format` — assigning it wholesale would have silently dropped the json_schema. Batch 232's `validate_timeout_ordering()` bounded the whole thing: the lease is `read + 120s` and must expire before the 720s stale-after guard, giving a **hard wall of 600s** on the read budget, so the derivation rate was re-based from Sonnet 4.6's ~15 tok/s to a still-pessimistic 45 against **87–99 tok/s measured** (24576 / 45 ≈ 546s, shipped 550s). Effort is the steepest cost lever in the config — `high` is +126% on today's per-brief cost against `medium`'s +11% — and `medium` shipped because the prose comparison that would justify `high` is blocked (233.8). Corrected in passing: `docs/claude-api-review.md`'s Sonnet 5 pricing (DECISIONS #308 was right — $2/$10 is standard, the 2026-09-01 rise cancelled) and `.env.example`'s `ANTHROPIC_MAX_TOKENS=1600`. No migration, no prompt-version bump. PostgreSQL CI **1482 passed / 0 skipped**; live acceptance run on the real stored packet returned `end_turn` at 16,157 tokens inside the ceiling with 34% headroom. **Recorded, not fixed:** an Anthropic spend-cap 400 reading "You have reached your specified API usage limits" classifies as `invalid_request`, so it returns 502 and fires **no** Batch 141 admin alert.
- [x] **Batch 244 — Packet-derived morning-output contract shipped** (PR #273, squash `7fa9c18`, DECISIONS #316): every morning packet records the exact output sections its evidence requires, the prompt requires those headings in order, and a warning-only structural guard records omissions without discarding a partly useful brief or paying for an automatic retry. The contract is conditional across sleep, metrics, thermal review, experiments, chronic actions and verdict; chronic actions and present sleep-stage values are explicitly carried. `/brief` renders the deterministic `VerdictHero` before actions, metrics and model prose, keeping the colour and label above the fold independently of model length. Prompt v41 deliberately invalidated the current v40 read; closeout regenerated today's artifact once and the real daily-loop lookup now returns all six sections. No model, effort, token ceiling, verdict logic, migration or shared-schema change.
- [x] **Batch 245 — Extracted deterministic morning-verdict boundary shipped** (PR #275, squash `69578b4`, DECISIONS #317): `services/morning_verdict.py` owns the central verdict entrypoint and its verdict-only support helpers with no reverse import, while `morning_analysis` remains the packet/model orchestrator and preserves compatibility re-exports. The 259-line policy body is unchanged apart from its public name; all 80 stored production morning-analysis rows across 24 prompt versions produced byte-identical canonical verdict JSON before and after. No prompt version, model, packet contract, migration, API or frontend change.
- [x] **Batch 246 — Acute-physiology verdict rail shipped** (PR #276, squash `5bd32e1`, DECISIONS #318): the deterministic verdict independently evaluates resting-HR and last-night-HRV excursions, corroborated overnight SpO₂/respiration surveillance, and missing required morning inputs. Bike-rest and GP-route actions remain signal-specific; wearable readings are never presented as diagnoses. The exact standing limitation and escalation text is stored and rendered on Home and `/brief`, ordinary eased-ride advice is suppressed when the rail requires rest, and prompt v42 carries the changed verdict contract. Closeout regenerated the latest complete day once from v41 and verified the real daily-loop lookup resolves the complete v42 artifact.
- [x] **Batch 249 — Statistics that carry their advice shipped** (PR #279, squash `edf26b5`, DECISIONS #321): every "measured" claim now travels with its 95% interval and is withheld when that interval crosses zero, and `compute_drivers` adjusts each association for calendar time — the one confounder every single-subject time series has — via a `calendar_day_ordinal` covariate that is deliberately not a driver key. The `confidence: moderate|high` word is gone: at the lever gate's own twenty-night floor it labelled p = 0.53 as `moderate`. Measured against production, `bedroom_peak_fan_speed` moves from **+0.345 to −0.471** against REM (the fan ran through a summer that ended), and the two gates together leave `select_lever('rem_sleep_pct')` returning `None` and `select_levers('sleep_score')` returning `[]` — **HS240-06's partial correlation alone would not have done it**, since `bedroom_critical_minutes` adjusts to −0.159, still above the 0.15 floor, and the interval (−0.379 to +0.079) is what closes it. `sleep_projection` loses its own looser copy of the gate — on 2026-09-03 it was naming `sleep_stress_avg`, a `CONCURRENT_DRIVERS` key, on Home, `/sleep` and an evening push — and consumes the shared `select_levers` instead; the deterministic risk logic (late/hard session, thermometer reading, forecast) deliberately stays outside the gate, because a statistical gate belongs on inference, not on observation. The experiment loop's floors rise to one full week per arm and a directional verdict now requires the difference's own interval to exclude zero, with `refuted` additionally having to rule a moderate association out; the constant is a floor rather than a default, since the live experiment stores `minimumPerResponse: 3`. Seventeen `proposed` delivery proposals for past workout dates gain an `expired` state through a daily job that deletes nothing. No migration, no prompt-version bump, no verdict, plan, provider, auth or hosting change.
- [x] **Batch 257 — The Anthropic boundary became one boundary, and the coach can ask for what it does not have shipped** (PR #288, squash `9f5cc83`, DECISIONS #328): 257.1's boundary question was answered wider than the row proposed — offered the raw `httpx` boundary (the row's own recommendation), the `anthropic` SDK for the chat path alone, or the SDK everywhere, Craig chose the third — so the batch is **the migration first, then the tool loop on top of it**, superseding the SDK clause of DECISIONS #47. The SDK replaces exactly one thing; the taxonomy (141), transport slugs (248), shared-deadline retry (248/232) and usage logging (233) stay owned here and all nine `generate_anthropic_text` callers were untouched. `max_retries=0` and per-phase timeouts keep the repo's contracts over the SDK's, both pinned by tests. **The image installs from the hashed `requirements.lock`, not `pyproject.toml`** — the near-miss that would have deployed a container with no `anthropic` in it — and it now carries two HTTP stacks, since `anthropic` 1.x is on `httpx2`. **Four read-only tools** over builders that already existed (nights, sessions, check-ins over a range; any earlier read's prose), each scoped to the asking profile by a toolbox that holds it, bounded at 4 uses over 3 rounds with `tool_choice: none` on the last so the answer is always prose. `omittedForLength` now names which trims are fetchable and with which tool, because promising a lookup for `knowledgeBase` — which has none — would trade a truthful refusal for a failed one. **Three of the row's claims were corrected before code:** 257.4's premise (0 cache reads across 275 stored generations is not evidence caching is broken — the chat path is the only caller that ever set `cache_control`, and chat turns store no `raw_response`; a live probe proved it works), 257.2's KB tool (redundant since Batch 256, so four tools not five), and 257.5 (a reworded sentence would have been a lie for two of the omissions). The second cache breakpoint is stated as a **trade**: −0.65× of the live block on a lookup question, +0.25× on a lookup-free one, break-even ~28%, with `coach_chat_used_tools` logged so the measured rate replaces the estimate. **Met on real production data, writing nothing:** asked his REM on 12 August (25 days back), the pre-257 path said it was not in front of it and the tool path answered 16 minutes against 63 last night — 16 is what the app recorded. Cost $0.0645 → $0.0746 (+16%); latency 4.9s → 16.9s, paid only when a lookup happens. Chat prompt `coach-chat-v11` → `v12`; `brief_chat` is UNFILTERED so nothing was withdrawn. No migration.
- [x] **Batch 260 — Past thermal, recovery and prescription lookups shipped** (PR #292, squash `a0ccf6d`, DECISIONS #332): three profile-scoped range tools bring the set from four to seven in one cache-key and prompt move. Bedroom results use the same sleep-window thermal review as live context and distinguish missing readings from a fine night; recovery collapses phase rows morning-first and labels the observation; prescriptions return active versions only and state that plan status is not execution. Provider JSONB is projected out. The live four-tool smoke corrected Mark's disputed week (all seven peaks 17.87–19.20°C, none above 20°C), returned Aug 7 recovery, and reconciled prescriptions with activities. Chat v13 → v14 is UNFILTERED; no artifact withdrawal or migration.
- [x] **Batch 250 — The REM premise audited shipped** (PR #280, squash `10078f3`, plus prompt-version follow-up PR #281, squash `fef792a`, DECISIONS #322): the app's most repeated claim about Mark's body was tested for the first time. New leaf `services/rem_architecture.py` reads Garmin's stored per-night stage series and finds the architecture **real** — REM by quarter runs **4.4% → 11.1% → 33.6% → 50.9%**, 84.5% in the back half, **198 of 212 nights back-loaded** — while median REM latency of **239 min** (physiological 70–120) and a **17.2-min first detected episode** (physiology expects the night's shortest) are the signature of a detector missing short early-night REM. So the *pattern* may be reported and the *magnitude* may not. The unlabelled `activityLevel` encoding was **proved** by reconciling seconds per level against the stored stage columns to within 0.0–0.6 min across twelve nights, not taken from documentation. Truncation is rejected (REM% flat against wake time, r = +0.003) but the lever is not: his wake time varies by only 47 min SD, so `protect_last_cycle` is graded **A** and is a lever he already keeps. **HS240-14's band re-derivation was computed and deliberately not applied** — rescaling by (1 − awake share) is arithmetically the denominator swap Batch 229 measured and rejected, and re-measuring on 437 nights halves light's in-band nights 133 → 66; the mismatch is **stated** instead, correcting the recorded "~0.73 points" to stage-dependent +0.8 to +4.7. All twelve levers carry an `evidence_grade` and its reason, six untrue mechanism claims were rewritten without deleting any action, and strong/weak levers rotate on separate cursors so every week carries at least one established mechanism. Editing the shared `REM_FRAMING_RULE` moved **two** prompts: morning **v44 → v45**, both trends buckets **v8 → v9**, and `remAgeBand` gained `bandBasis`/`measurementBasis` so the trends prompt no longer names fields its packet lacks. **The orphan check drove the real lookups and returned nothing orphaned** — neither morning lookup filters on `prompt_version`, and the Trends page's current window (2026-09-01) held no narrative at any version — so no regeneration was required or performed. No migration.
- [x] **Post-v2 review remediation** — v1+v2 code/security/functional review (`docs/reviews/v1-v2-review.md`); fixes shipped: Red-never-VO2 delivery gate (P1-2 — PR #14, #75); web CSP/headers + `react-router-dom` bump + CI dependency-audit gate (P2-1/2/3 — PR #16, #76); prod API docs disabled + stricter JWT-secret validator (subsequently retired with JWT auth in Batch 160) + backup `PGPASSWORD` (P3-5/6/7 — PR #17, #78). Open + optional: P3-4 (scheduler per-profile isolation), P3-9 (hygiene)
- [x] **Auth simplification Phases 1-2** — passwordless device-token activation live (migration `008`; initially dual-path `get_current_user`; `POST /api/v1/auth/activate`; `python -m src.activate` CLI; `/activate` PWA route — #73-74/#77), followed by the device-token-first PWA soak (PR #19, #79). The Phase 3-4 retirement of that temporary PIN/JWT fallback shipped in Batch 160 below
- [x] **Auth simplification Phases 3-4 / Batch 160 shipped** — device-token-only `get_current_user`; activate/me/revoke-only auth router; PIN/JWT frontend/API/helpers/dependencies removed; migration `023` anti-stranding gate + legacy-refresh revocation + PIN/lockout-column drop; JWT config and Railway secrets removed; recovery runbook added. Shipped via PR #189, squash `a0dd28c`, with exact-SHA production and schema verification (DECISIONS #240)
- [x] **Batch 161 — Concurrency, idempotency & workload budgets shipped** — atomic server-side activation plus client request coalescing; migration `024` generation identities and reclaimable leases; artifact-scoped transaction locks that reuse identical morning/post-session paid work while preserving changed-input history; fail-fast per-user/global Anthropic and Piper slots; and shared per-profile authenticated route budgets. Shipped via PR #190, squash `bc057ea`, with exact-SHA production, schema, auth-gate, and runtime-error verification (DECISIONS #241)
- [x] **Batch 172 — Installed-PWA activation entry shipped** — `AccessPage` accepts a pasted activation link or bare code (`apps/web/src/lib/activation.ts`) and calls the existing `activateDevice`, so the iOS home-screen install — whose storage is isolated from Safari — can authenticate its own device token, closing a Batch 160 regression that left the standalone app with no way in. Frontend-only, no migration. Shipped via PR #191, squash `3449c7e`, with exact-SHA production and a prod `/access` browser smoke (DECISIONS #242)
- [x] **Batch 162 — Learning-memory integrity shipped** — proposal confirmation is exact-wording only and revalidates every current user-owned cited source before the KB write; learned statements are structurally delimited as untrusted quoted data behind one fixed instruction/data guardrail in morning plus all four post-session prompts; cross-user proposal tests and an all-route auth inventory pin ownership. No migration or verdict/safety-rule change. Shipped via PR #192, squash `3a58debe`, with all CI waves green and exact-SHA production verification (DECISIONS #243)
- [x] **Batch 168 — Absolute readiness anchor + baseline-drift alarm shipped** — the soft-sleep override floors readiness at `max(personal 84-day median, 60)`, while two sufficiently sampled calendar 42-day halves emit a structured warning when the recent median falls by at least five points. The alarm is narrative-only and cannot set or soften Green/Amber/Red. No migration or shared-schema change. Shipped via PR #198, squash `d6fa01c`, with all implementation CI waves green and exact-SHA production verification (DECISIONS #249)
- [x] **Batch 174 — Honest analysis packets shipped** — post-workout reads ground the next two calendar days in active `planned_workouts` rows before consulting `weeklyRhythm`, and morning reads distinguish exercise-only status from yesterday's all-day Garmin stress and Body Battery cost even when no exercise occurred. The added context is narrative-only and cannot recolour Green/Amber/Red. Backend-only, no migration or shared-schema change. Shipped via PR #203, squash `b051b7c`, with all final CI waves green and exact-SHA production verification (DECISIONS #254)
- [x] **Batch 180 — Completed-day Garmin aggregates shipped** — the morning sync re-reads D-1…D-3 through the existing retry/upsert path; stress and Body Battery are usable as whole-day values only when their raw local coverage windows prove the day closed, and incomplete stress is excluded from driver inputs. The guarded repair rewrote the 42 affected 2026-06-21→2026-08-01 rows, after which all 404 closed production rows proved complete; eight `db_history` baselines were rebuilt. Backend-only, no migration/shared-schema/verdict change. Shipped via PR #209, squash `70443e7` (DECISIONS #260)
- [x] **Batch 181 — Observed-data honesty shipped** — every CheckMark surface describes figures as what the app recorded and treats a conflicting own-device display as better evidence for that observation, while the deterministic verdict, Red-never-VO2, safety floors, plan/completion state, and propose/confirm remain authoritative. Backend prompt-policy/tests/docs only; no migration/shared-schema/endpoint/frontend/provider/auth/hosting/verdict change. Shipped via PR #210, squash `65f7e87` (DECISIONS #261)
- [x] **Batch 182 — Context-aware chronic action shipped** — explained or expected Reds are qualified from stored check-in causes and recovery/HRV/RHR evidence before cluster escalation; a qualifying short cluster can only offer a same-training-week hard↔easy rearrangement, while planned recovery/taper/consolidation blocks suppress redundant structural action and the sustained-marker deload remains unchanged. Existing holiday/check-in state supplies durable context; no migration, new reason form, endpoint, provider, auth, hosting, or deterministic-verdict change. Shipped via PR #213, squash `7819434` (DECISIONS #263)
- [x] **Batch 194 — Bounded Red-cluster exclusions shipped** — endogenous `training_load`/`deliberate_rest` reasons always count; one newest acute `alcohol`/`illness`/`travel` Red may be excluded for no more than two days only when HRV/RHR stay unstrained. Clearing or replacing a deload signal expires future undecided no-event chronic-deload offers with idempotent audit evidence, without touching decided/cloud-backed rows or the daily verdict. Backend only, no migration or shared/frontend contract change. Shipped via PR #227, squash `813c449`, with all CI waves green and exact-SHA Railway/Vercel production plus deployed-container policy verification (DECISIONS #276)
- [x] **Batch 195 — Observable scheduled-job failures shipped** — poisoned morning write steps recover before verdict generation; every real scheduler/external invocation has a typed outcome, migration `027` records it independently in operator-only `job_runs`, and degraded/failed external runs exit non-zero. A post-successful-`main`-CI workflow alerts if Railway-direct or Vercel-proxied health does not reach the exact merge SHA within 15 minutes. The in-process scheduler and 20:30-only backstop stay enabled pending Craig's separate hosting decision. Shipped via PR #228, squash `2b47745`, with all CI waves green, the freshness workflow passing its first production run, and live migration/RLS/run-ledger verification (DECISIONS #277)
- [x] **Batch 196 — Backup restore proof shipped** — the external runner now exposes `backup-drill`, which restores the newest `coach_*.dump` into `BACKUP_RESTORE_DATABASE_URL` with `pg_restore --clean --if-exists --no-owner` and asserts schema/data invariants: coach table count, Alembic version, profile rows, analysis rows, and zero restored `activity_timeseries` rows because that replayable table is definition-only in the dump. Backup and restore-drill failures emit structured `operator backup alert` logs outside the end-user push/profile model and exit non-zero through Batch 195's job-result boundary. Runbooks define a weekly Sunday 04:00 UTC drill after the daily backup plus encrypted off-site copies with RPO/RTO. Shipped via PR #229, squash `b78a4f2`, with branch, PR-context and post-merge `main` CI green, the production freshness workflow passing, and exact-SHA Railway/Vercel production verification. No migration (DECISIONS #278).
- [x] **Batch 197 — Brief-consistent unprompted speech shipped** — morning-backed transitions compare today's stored morning packet with the latest stored prior packet, so the state-change coach speaks from the same chronic-action and weekly-mix state Mark's brief used and treats a missing comparison side as unknown. The seven-day global budget is a ranked spend: chronic action > experiment outcome > weekly mix, with one strictly higher-ranked pre-emption recorded in the existing analysis packet. Active holidays suppress the job before candidate generation. No migration, verdict, plan, endpoint, frontend, provider, auth, or hosting change. Shipped via PR #230, squash `972c5be`, with branch, PR-context and post-merge `main` CI green, the production freshness workflow passing, and exact-SHA Railway/Vercel production plus deployed-container policy verification (DECISIONS #279).
- [x] **Batch 199 — Fail-closed prompt floors shipped** — ten shared coaching floors each carry canonical wording, a semantic recognizer and an inverted negative control; real Anthropic-calling modules are discovered from the service tree and must be audited or explicitly exempt. Local-time ownership covers morning and every post-session read, and the deterministic load, sleep-credit, cumulative, readiness-trend and chronic-action protections are centrally guarded against narrative softening. Conversation learning is versioned/provenanced, and speech-side mutation tests inspect real stored plan/verdict state. Backend prompt-policy/tests only; no migration, endpoint, frontend, provider, auth, hosting, verdict or plan-behaviour change. Shipped via PR #232, squash `88a8441`, with all CI waves green and exact-SHA Railway/Vercel plus deployed-container policy verification (DECISIONS #281).
- [x] **Batch 200 — Rendered contrast and touch floors shipped** — the affected light-mode UI text now uses semantic text tokens instead of decorative fill tokens, light `--text-muted` clears elevated surfaces, the sleep-calendar selected foreground token is defined, and daily-path controls clear the 44 px hit-area floor. New Playwright coverage asserts rendered visible-text contrast on representative pages in both themes and rendered control boxes on the primary daily path, so the guard touches computed DOM properties rather than CSS declarations. Frontend-only, no migration or durable decision. Shipped via PR #233, squash `2608646`, with local web gates, branch/PR/main CI, Vercel preview, production freshness, exact-SHA Railway/Vercel health, web/protected-route and live-asset smokes green.
- [x] **Batch 201 — Verdict-ladder residuals shipped** — raw-Red sleep credit may rise only to Amber; Low readiness relaxes as load-driven only with positive recovery evidence, observed ACWR ≤1.30 and no recovery clock above 24 hours; the shared Amber transform keeps its 75% duration cut and Zone-2 hold while capping harder work at 94% FTP. Backend only, no migration or shared/frontend contract change. Shipped via PR #234, squash `c6e5f21`, with all final CI waves green and exact-SHA Railway/Vercel plus deployed-container boundary verification (DECISIONS #282).
- [x] **Batch 185 — Proactive weekly review delivery shipped** — Sunday 18:00 Europe/London now generates the ending ISO week's idempotent review, delivers its full markdown once as an analysis-anchored assistant turn in the app-wide coach conversation, sends one conclusion-bearing deep-link push, and exposes an unseen weekly turn through a per-profile client-side marker. A dedicated DST-safe Railway cron service complements the in-process scheduler, with a PostgreSQL advisory lock making overlap safe. Monthly remains manual; holidays skip; no migration or new endpoint. Shipped via PR #216, squash `368ef69` (DECISIONS #265-266)
- [x] **Batch 186 — Week-ahead guidance shipped** — weekly reviews now carry a deterministic `weekAhead` packet for the coming Monday-Sunday week: the forward `TrainingWeekService.build_window` schedule, active plan blocks, the week's own mix targets, hard/quality sessions, the hardest planned day and the previous night that protects it. Review prompt v7 folds this into the existing Sunday weekly-review coach message rather than creating a second push; monthly reviews stay retrospective with `weekAhead: null`. The packet is explanatory-only (`classificationImpact: none`) and cannot move the deterministic verdict or propose/confirm rail. No migration, shared schema, endpoint, frontend, provider, auth, or hosting change. Shipped via PR #217, squash `ccaed51` (DECISIONS #267).
- [x] **Batch 187 — State-change coach turns shipped** — `StateChangeCoachService` detects transitions in already-computed state (Batch 182 chronic action, experiment outcomes, and weekly-mix at-risk buckets), ranks chronic > experiment > mix, and writes at most one assistant turn per profile-local seven-day window into the app-wide coach thread with controlled origin `state_change`. It derives previous state from existing analysis packets rather than a new marker table, drops suppressed lower-ranked transitions instead of queueing them, and adds no push type. Stored `state_change_coach` audit rows declare `verdictImpact: none` and `planMutation: none`; Green/Amber/Red, safety floors, Red-never-VO2 and propose/confirm are unchanged. Shipped via PR #218, squash `a777da1`, with all branch/PR/post-merge CI waves green and exact-SHA Railway/Vercel production verification (DECISIONS #268).
- [x] **Batch 188 — Coach-conversation & prompt-policy integrity review shipped** — lane 1 of the 2026-08-05 wave-2 five-lane audit, diagnose-only. Maps the coach's spoken layer by what actually calls a model: 17 version constants but only 10 Anthropic-calling modules, each with an explicit in-audit/out-of-audit disposition. Establishes that `state_change_coach` is not a prompt surface at all (no model call, hand-written templates), that the genuinely uncovered LLM surface is the unversioned `conversation_learning`, and that Batch 181's flagged own-device-vs-deterministic contradiction is not real — it is bounded in the floor sentence, restated in all eight read prompts and disambiguated by `ANTI_SYCOPHANCY_RULE`. The hard boundary is confirmed intact: nothing spoken can move Green/Amber/Red, a safety floor, Red-never-VO2 or plan state. Report `docs/reviews/BATCH_188_COACH_CONVERSATION_REVIEW.md` ranks 2 High / 8 Medium / 7 Low (`CC188-01…20`) with `file:line` evidence and review-local remediation stubs; no ledger batch numbers are allocated until the whole wave is triaged. No product code, prompt text, prompt version, floor, verdict logic, migration, config or production data changed. Shipped via PR #219, squash `0d9384f` (DECISIONS #269).
- [x] **Batch 189 — Code review of the 157–187 delta and the new rails shipped** — lane 2 of the 2026-08-05 wave-2 five-lane audit, diagnose-only, over `7e77169..cc344f0` (82 commits, 228 files, +25,086 −3,362). Verifies each batch's "boundaries untouched" claim by tracing the data path rather than re-reading the diff, and **nine of ten hold**: Batch 173's `verdict_scaling.py` is provably downstream of the verdict, 176/177's `body_metrics.py` is read-only, 180's coverage guard genuinely gates the driver correlation while the verdict's only load inputs sit outside it, 178's `build_window` refactor is behaviour-preserving by equivalence, 179's nullable anchor is handled by every consumer, and 185's advisory lock is taken before its existence check. Also records a checked non-finding: `022`/`024` enable RLS without policies, but so do `015`/`019`/`020`/`021` — consistent, not an omission. The tenth claim fails and leads the report: Decision #268 names Batch 185's launcher as Batch 187's visibility rail, but the unread dot is hard-coded to `originKind === 'weekly_review'`, so a `state_change` turn lights nothing and pushes nothing. Second High: only the two jobs added by Batches 185/187 roll back, so one DB error poisons the shared Session and aborts the morning pipeline before the verdict — reproduced by execution. Report `docs/reviews/BATCH_189_CODE_REVIEW.md` ranks 2 High / 9 Medium / 9 Low (`CR189-01…20`) with `file:line` evidence and review-local remediation stubs; no ledger batch numbers are allocated until the whole wave is triaged. No product code, migration, config or production data changed, and no production database queried. Shipped via PR #220, squash `1839f79` (DECISIONS #270).
- [x] **Batch 190 — Data / security / ops review refresh shipped** — lane 3 of the 2026-08-05 wave-2 five-lane audit, diagnose-only, grounded in live read-only Supabase/Railway/Vercel evidence rather than repo reading alone. **The data boundary and the new API surface pass.** Production is at Alembic `026`: all 28 `coach` tables have RLS enabled, the four legacy client-facing tables carry the nine policies hardened by migration `025`, the other 24 have no policies and therefore deny all rows to non-owner roles, `anon`/`authenticated`/`service_role` hold no `USAGE`/`CREATE` or table grants on `coach`, no `coach` views, cross-schema foreign keys, triggers or function bodies bridge to the co-resident `public` app, and Supabase's advisor reports zero `coach` WARNs (24 informational deny-all notices only). The ten routers changed since `7e77169` expose 40 current endpoints — one deliberately public activation route, 39 reaching `get_current_user`/admin — and the repo-wide guard covers 91 routes with exactly four permitted public method/path pairs; the rolling coach thread filters by `user_id`, an optional read anchor is ownership-checked before context or model, unknown `originKind` normalizes to the controlled `general` origin, and cross-user learning-proposal list/mutation returns 404 with a regression proving no knowledge-base write. **The batch row's ephemeral-filesystem claim is corrected:** `api-volume` is ready and mounted at `/data/backups`, and the 4/5/6 August archives are owner-only PostgreSQL 17 custom-format dumps (latest 7,842,096 bytes, 27 `coach` table-data entries, `activity_timeseries` definition kept and rows excluded) with valid TOCs; the settled-stream count+timestamp guard and the empty-parse protection hold, so the 4 August egress mitigations are live. **What fails is the gap between recent success and dependable operation, and that leads the report:** Railway still marks the API `sleepApplication=true` while 10 of 11 externally runnable jobs live only in that process's in-process APScheduler (only `weekly-review` has an external cron); every scheduler coroutine catches its top-level exception and returns normally so `run_scheduled.py` exits 0 on internal failure; seven backup-failure audit rows spanning 29 July–4 August paged nobody, and the archive has been TOC-inspected but never restored into a disposable database — on the Supabase Free plan that is the sole recovery system. Deploy freshness has the same shape: the SHA is exposed and was current during the review, but nothing compares it with GitHub `main`, so close-out remains the only detector of a dropped webhook. Owner-role RLS bypass, the shared public-app/project/quota blast radius and unmonitored org egress round out the list. Report `docs/reviews/BATCH_190_DATA_SECURITY_OPS_REVIEW.md` ranks **3 High / 4 Medium / 2 Low** (`DS190-01…09`) with ranked evidence, an evidence ledger and review-local remediation stubs; no ledger batch numbers are allocated until the whole wave is triaged. No product code, migration, config, policy or production row changed — every production query was read-only. Shipped via PR #221, squash `b056558` (DECISIONS #271).
- [x] **Batch 191 — Coaching-integrity audit refresh shipped** — lane 4 of the 2026-08-05 wave-2 five-lane audit, diagnose-only, re-running the `COACHING_INTEGRITY_AUDIT.md` framework against the current engine and against the live `coach` schema. **Kickoff rule: a remediation counts as closed only when it is observed working on real data, not when the code implementing it is present.** On that rule **F2 is closed and fired for real** (2026-07-29: ACWR 1.61 with 1502 minutes on the recovery clock set `trainingLoadCap.applied=true` and turned a Green into an Amber), **F4 is closed and fired for real** (2026-07-31: `cumulativeEscalation.applied=true` made a Red out of a day whose sleep score was 76), **F3 and F5 are closed** (probes confirm a credited 74 is held at Amber unless HRV, resting HR, readiness and the check-in all corroborate, and that absence is neutral rather than positive evidence), **F8 stays RESOLVED** with no narrative softening on any non-Green morning, and **F9 plus both Batch 155 stubs shipped** (learned context 12 items / 365 days, corrections 5 / 45 days, `ANTI_SYCOPHANCY_RULE` in the chat floors). **F1's absolute anchor is load-bearing on 12 of 12 mornings:** the persisted 84-day personal readiness median is 50 (Q1 28, Q3 61), so `readinessEffectiveFloor` resolved to the absolute 60 rather than the personal centre (50.0–53.5) every day — without Batch 168 the soft-sleep override would be testing against 50. **One new gap opened, in the old shape, and it inverts a property the original audit credited:** the audit's second pillar was that the one gate-relevant input the user can edit can only ever *harden* the light. That still holds for the daily light and no longer holds for the structural rail — Batch 182's Red qualification lets one matching phrase in the persisted check-in text retire a Red from the chronic cluster, unconditionally, uncapped, undecaying and with no requirement that the physiology agree. Observed live: 08-01 → 08-04 carried `chronicAction.triggered=true, redMorningCount=2` and a seven-day deload whose first four sessions were approved and pushed; on 08-05, the first morning after Batch 182 deployed, both Reds became `explained_by_check_in` (07-31 `training_load`, 08-01 `alcohol`), the count fell 2 → 0 and the escalation switched off — with 08-01's resting HR at 48 against its own ceiling of 45, and two undecided `chronic_deload` proposals left standing for 08-08/08-09. The second High is structural: `daily_metrics` holds one mutable row per day that the evening sync overwrites (`recorded_at_utc` 19:00–21:30 on 12 of 14 days) while the verdict is computed at wake, so the packet's readiness exceeds the surviving row on 11 of 18 mornings and its recovery clock is lower on 12 of 18 — and Batch 182's `expected_training_debt` exclusion, the 84-day baselines the personal floors key off, the trend alarm and the chronic misses all read the evening value. The spoken layer has not undermined the deterministic one, largely because it has barely spoken (0 `state_change_coach` turns ever, newest scheduled `weekly_review` 2026-06-29, 0 sycophancy attempts across 41 user turns) — but none of the five deterministic protections added since Batch 155 (`trainingLoadCap`, `sleepCreditCeiling`, `cumulativeEscalation`, `readinessBaselineTrend`, `chronicAction`) is in `coach_policy.FLOORS`, so their non-softening rules are hand-written into one prompt, unprotected by the drift test, and not inherited by the chat. Verdict distribution across the three audit windows is 48% → 71% → 75% Green, reported and explicitly not explained on 12 mornings. Report `docs/reviews/BATCH_191_COACHING_INTEGRITY_REFRESH.md` ranks **2 High / 5 Medium / 1 Low** (`CI191-01…08`) with `file:line` and real-data evidence and review-local remediation stubs; a Mark-safe scorecard ships at `docs/reviews/BATCH_191_MARK_SCORECARD.md`; no ledger batch numbers are allocated until the whole wave is triaged. **Grade: B+ held, for entirely different reasons** — closing CI191-01/02 is what moves it to A−. No verdict logic, threshold, ladder branch, prompt, prompt version, plan, proposal, migration, config or production row changed; every production query was read-only and the two orphaned proposals were deliberately left in place. Shipped via PR #222, squash `92453a7` (DECISIONS #272).
- [x] **Batch 192 — Full-app UX / live-app review shipped** — lane 5 and the last of the 2026-08-05 wave-2 five-lane audit, diagnose-only, walking every route against live production data through the local bundle proxied to the production API (the Batch 156 method), at 390×844 in light and dark, with browser-only response fixtures used only for the two surfaces production provably lacks — verified before being simulated, since `coach.brief_messages` holds zero `state_change` and zero `weekly_review` rows, ever. **Every route works:** 15 of 15 rendered substantive production content in both themes, with zero page-level horizontal overflow across 30 captures, zero script or console errors, zero API responses ≥ 400, no blank sheet and no infinite spinner. Batch 156's `UX156-01` is closed (Coach memory loads and renders) and `UX156-02` is closed (one device row, not two); dark mode is contrast-clean on all 15 routes; Batch 183's local-date separators and per-message times work exactly as specified; and Batch 185's unseen marker works for the origin it knows about. **The whole-app property this lane exists to judge does not hold, and three independent defects compound on one surface — the coach.** `CoachLauncher.tsx:126` passes `'fixed right-4 z-tabbar tap-target relative'` to `cn()`, and because `fixed` and `relative` are both Tailwind position utilities tailwind-merge discards `fixed`: the launcher computes `position: relative; left: -16px`, renders in normal flow at the end of the layout (`rect.y` 2176 on a 2300 px page in an 844 px viewport, `inViewport: false`) and is clipped 16 px off the left edge — introduced by Batch 185's own commit `368ef69`, which added `relative` to anchor the new unread dot, and live in the deployed production bundle at desktop width too. The thread then opens at `scrollTop: 0` of a 28,380 px pane in a 388 px window, so the newest turn — where every proactive message lands — is 27,992 px below the fold and the first thing shown is 14 days old, on a 60-message window already truncating a real 82-message history with no "load older" affordance. And a failed `GET /api/v1/coach/messages` renders as "Nothing here yet. Ask whatever's on your mind.", because the launcher collapses every non-success state to an empty list with no error branch — 82 messages of coaching history read as deleted, with an invitation to start over. Had the Sunday review fired on 2026-08-09 as designed, it would have arrived on a button the user cannot see, in the one part of the pane that is never on screen. Batch 189's `CR189-01` is confirmed at the UX layer by execution (a `weekly_review` fixture lights the dot and renames the control; an identical `state_change` fixture lights nothing), and a wave-1 finding re-opens past the batch meant to close it: 75 text nodes across 13 of 15 light-mode routes fail WCAG AA, including the active bottom-tab label at 3.55:1, because Batch 163 defined the correct `*-text` tokens but the decorative fill tokens are still used as text — and `lib/semanticTextContrast.test.ts` stays green because it checks nine tokens against `--surface` in a CSS file and never renders a page. Report `docs/reviews/BATCH_192_UX_LIVE_APP_REVIEW.md` ranks **3 High / 5 Medium / 2 Low** (`UX192-01…10`) with `file:line`, measured geometry and 44 committed screenshots plus three machine-readable records in `docs/reviews/batch-192/`; remediation stubs `R192-A…J` stay review-local placeholders and no ledger batch numbers are allocated until the whole wave is triaged. No product behaviour, styling, component, prompt, plan, migration, config or production row changed; every fixture, the simulated 503 and the held `POST` were fulfilled inside the browser and never reached the production write path or the model provider, and the single review credential was revoked and verified dead. Shipped via PR #223, squash `1f7507e` (DECISIONS #273).
- [x] **v3 Batch 19** — strength watching-brief shipped (PR #21, #80): advisory-only `GET /api/v1/strength-brief` + `strengthBrief` in the daily-loop envelope; `is_strength_activity` delegates to `exclude_from_recovery` (Batch 8/Decision #49); `compute_strength_rollup` is a pure function computing 4w/12w `WindowStats` (session count, duration, load proxy, sessions/week) and trend from first-vs-second-half session rates; `StrengthBriefService.brief` is read-only; recovery-isolation invariant (#49) explicitly tested (no verdict/recovery fields in result, flag never mutated). No migration, no LLM, no new cron
- [x] **v3 Batch 20** — weekly & monthly deep reviews shipped (PR #23, #81): deterministic `compute_review_rollup` (pure, DB-free) aggregates a period's sleep/recovery/load+adherence/morning-verdicts/thermal into reproducible averages, counts, by-type load and first-vs-second-half trends; `ReviewService` reuses the Batch 19 strength brief + Batch 17 insights and generates the narrative through the thin Anthropic Messages boundary (#47, fakeable), stored in `analyses` as `weekly_review` / `monthly_review`; calendar-aligned windows (ISO week / calendar month) make `run` idempotent per period; `GET /api/v1/reviews/{period}` previews and never writes (#71), `POST /…/run` generates + stores; `/reviews` PWA tab. No migration, no new cron
- [x] **v3 Batch 21** — year-on-year & seasonal trends shipped (PR #24, #82): deterministic `compute_trend_windows` (pure, DB-free) buckets daily history into comparable month/season windows (meteorological seasons; Dec → next year's winter) with per-metric count/mean/median/min/max over 9 metrics, honouring the SpO2/HRV reliability cutoff (#45) *in the aggregation* with an explicit `excludedCount` (#44 provenance); `compute_year_on_year` computes same-period-vs-prior-year deltas requiring ≥5 samples both sides, else degrades to `insufficient_history` (true YoY ~Mar 2027); `TrendsService` reads the rows; the optional narrative reuses the Batch 20 Anthropic boundary (`AnthropicReviewClient` gained a backward-compatible `system_prompt` override) and stores to `analyses` as `seasonal_trend`, idempotent per window, reporting insufficient history deterministically without calling the model; `GET /api/v1/trends/seasonal|year-on-year|narrative` preview and never write (#71), `POST /…/narrative/run` generates + stores; `/trends` PWA tab. No migration, no new cron
- [x] **Batch 57 — data truth in reviews/trends shipped** (PR #79, DECISIONS #130): extends the Batch 20/21 packet contract with explicit review coverage/sample counts, first-half → second-half trend evidence, and source-state flags for missing plan rows / untracked strength so narrative prompts cannot turn absent inputs into "zero sessions" or "strength stopped". Review/trend prompt versions move to v3 and require from→to numbers plus sample counts for trend claims. Reviews API/shared schema and `/reviews` expose the coverage/source caveats. No migration, no new endpoint, and no speculative prod backfill; production smoke verified Railway + Vercel same-origin health on squash `4e0497a`, web `/` and `/reviews` 200, and the review/trend read paths 401 unauthenticated direct and via Vercel.
- [x] **Batch 58 — sleep-stage age-comparison table shipped** (PR #80, DECISIONS #131): extends the existing morning-analysis `ageComparison` packet with a sibling `sleepRows` group so Home keeps the compact Batch 55 folded age descriptors while the `/sleep` hub gets the deeper read Mark asked for. `age_norms.py` now carries coarse age-band norms for sleep duration plus Deep/Light/REM/Awake stage mix and Restless count; stage comparisons use percentages of measured sleep rather than raw minutes so the comparison tracks sleep shape across different total durations. `morning_analysis._age_comparison` threads the synced sleep fields through, shared schemas parse the widened payload, and `/sleep` renders a dedicated "Sleep stages vs your age" table. No migration, no new endpoint, no verdict/prompt change. PR #80 merged as squash `9c96bb6`; a narrow follow-up formatting commit `080e763` restored the repo-wide `ruff format --check` gate on `main`, and production smoke verified Railway + Vercel same-origin health on final SHA `080e763`, web `/` and `/sleep` 200, and unauthenticated `GET /api/v1/daily-loop` 401 direct and via Vercel.
- [x] **Batch 59 — chronic-pattern suggestions shipped** (PR #81, squash `fb90e3e`, DECISIONS #132): adds deterministic, read-only chronic sleep suggestions to `/api/v1/daily-loop` as optional `chronicSuggestions`, using a 4-week evidence window, at least 21 observed nights, Batch 58 age norms for stage/duration misses, existing personal baseline bands for related recovery markers, and measured sleep drivers from `InsightsService.drivers()` to prioritise the action mapping. `ChronicSuggestionsCard` renders inside the shared `SleepSnapshotBody`, so Home and `/sleep` show the same insufficient-history/clear/active state and evidence/actions. No migration, no new endpoint, no `analyses` row, no LLM call, and no verdict/delivery-rule change. Production verified on merge SHA `fb90e3e`: Railway + Vercel same-origin `/api/v1/health` both returned that SHA, web `/` and `/sleep` returned 200, and unauthenticated `GET /api/v1/daily-loop` returned 401 direct and via Vercel.
- [x] **Batch 61 — age-adjusted sleep norms & real age-adjusted score shipped** (PR #84, squash `7936fcb`, DECISIONS #135): replaces the flat Garmin `+4` with a pure `services/sleep_scoring.py` recompute from stored Garmin sleep sub-scores, stage seconds, and profile age/sex. Sleep-stage age rows now show healthy bands plus nullable Garmin young-adult targets for contrast; Restless is descriptive-only. Morning analysis, DB-history baselines, reviews, and chronic patterns use the central scorer where profile context exists, while older stored rows remain a fallback. `PROMPT_VERSION` is `morning-analysis-v4-2026-07-06`; Garmin Poor readiness remains a cautious gate, verified against Mark's real nights before ship. No migration, no new endpoint, no historical backfill by default. Production verified on merge SHA `7936fcbb0cb7e48e7ff03f6eeadd81f81c2e3523`: Railway + Vercel same-origin health returned the SHA, web `/` and `/sleep` 200, and unauthenticated `GET /api/v1/daily-loop` 401 direct and via Vercel. **Batch 93 follow-up (PR `9ee1f5c`) keeps Restless fully honest to that contract:** the descriptive-only row still renders for context, but it no longer emits a fabricated nightly `ageAverage`; the shared/web payload now carries `ageAverage: null`, and the age-adjusted score remains unchanged because Restless still has no sleep-stage band.
- [x] **Batch 65 — Separate cycling & strength + correct Mon/Sat mapping shipped** (PR #89, squash `cc445ac`, DECISIONS #138): Plan No. 2 now keeps cycling and strength as separate plan rows. Mondays are the Dumbbell full-body session; build-week Saturdays are a ride (`bike_endurance`, "Z2 + Neuromuscular") plus a Bodyweight `strength_maintenance` row on the same date using version-as-slot (ride v1, strength v2); recovery/consolidation/taper Saturdays remain ride-only. `import_plan` assigns incrementing per-date versions and `swap_day` scopes target detection by workout category, so moving a ride never drags strength/flex rows and ride-for-ride swaps preserve same-day strength. No migration, no plan-editor UI, no bike-prescription rewrite, and verdict / #133 / #134 / #135 / Red-never-VO2 invariants are unchanged. Production closeout re-imported the plan forward from 2026-07-13 (13 blocks / 87 workouts), verified 65 bike + 22 strength rows through 2026-10-11, reconciled 65 bike sessions to Zwift, and smoke-tested Railway + Vercel same-origin health on the merge SHA.
- [x] **Batch 66 — Swap-first recovery guidance shipped** (PR #90, squash `73c2edf`, DECISIONS #139): on an Amber/Red morning with a hard bike session scheduled, the verdict leads with a concrete one-tap week swap (`plan_swap_first`, reusing the Batch 66/`weekly_restructure` spacing primitives) instead of only offering to soften the session; softening remains the fallback. New `coaching_protocol` KB section records the swap-first preference; `SwapSuggestionCard` fires the existing `swap_day` action. No migration, no new endpoint; Green/Amber/Red, #133, #134, #135, and Red-never-VO2 unchanged. A follow-up (PR #91, squash `6643e3a`) fixed `weekly_restructure.apply_for_week` to preserve a split day's strength row instead of dropping it. Production verified on the merge SHA.
- [x] **Batch 67 — Real structured bike workouts + harden delivery parsing shipped** (PR #92, squash `5652c24`, DECISIONS #140): every bike session in `plan_no2.json` was a single collapsed block, so delivery produced a flat 55%/154 W VO2 ride, Z2 graded at the top of its band (en-dash defeated band-averaging), and drifted durations. `_expand_step` (`workout_delivery.py`) gains a ramp raw-step form so warm-up/cool-down ramps are real ramp IR steps, not flat; `_power_pct` no longer silently falls back to 55% on an unresolvable target — it raises 422, and a new import-time validation pass (`validate_deliverable_bike_workout`) rejects an unresolvable/single-block/no-ramp/duration-mismatched bike workout before it reaches Zwift; the band regex accepts the unicode dash family and collapses a band to its midpoint (`"65–72%"` → 68%). All 65 `bike_*` workouts were re-authored from the source doc (`Full 13 Wk. 2121 Plan No. 2 Start 06.07.26.docx`) into multi-step `steps` with `duration_min` tracing the summed steps; day placement (Dumbbells Mon / Bodyweight Sat) and FTP 280 W are unchanged from Batch 65. No migration; verdict / #133 / #135 / Red-never-VO2 invariants untouched. Closeout re-imported the plan forward from the resume Monday (2026-07-13, 13 blocks / 87 workouts) and reconciled all 65 bike sessions to Zwift (VO2 spot-checked as a real warm-up ramp + 5×2 min @120% intervals + cool-down ramp, not a flat block); production verified on the merge SHA.
- [x] **Batch 68 — Grade what he actually rode shipped** (PR #93, squash `76307c7`, DECISIONS #141): post-workout analysis now selects the latest pushed delivery proposal IR for the planned ride (workout-id first, same-date legacy fallback) before falling back to the planned row, so an accepted Amber/Red/manual override is graded as the workout actually delivered to Zwift. The packet carries `gradingTarget` and `workoutAdherence`/`changeSummary`; `PROMPT_VERSION` is `post-workout-analysis-v4-2026-07-09`. No migration; interval grading maths, whole-ride context guardrails, verdict / #133 / #135 / Red-never-VO2 unchanged. CI passed in both branch-push and PR-context waves; production smoke passed on Railway + Vercel same-origin health (`sha=76307c7`), web `/` 200, and auth-gated `GET /api/v1/daily-loop` 401 direct and via Vercel.
- [x] **Batch 69 — Accept = logged; move session-logging post-ride shipped** (PR #94, squash `1288f85`, DECISIONS #142): approving an eased/substituted ride now seeds `PlannedWorkoutAdherence` idempotently (`status='modified'`, accepted-adjustment `type`/`intensity`/`changeSummary` in `actualWorkoutJson`, `source='accepted_adjustment'`) so the app logs its own accepted change instead of asking Mark to re-type it. `/check-in` no longer asks "How did your sessions go?"; that logger moved onto the Batch 60 completed-ride Today-card flow as one combined post-ride form (Outcome, Actual minutes, and when changed: what he did instead / target intensity / what changed) saving both the ride check-in and the adherence together, feeding the Batch 68 grading read. CI caught two case/ordering bugs before merge (fixed in the same PR): `_accepted_adjustment_summary` compared a normalized `"Amber"/"Red"` verdict against lowercase literals, and `_accepted_adjustment_target` preferred a generic power-cap message over the more informative zone/duration text. No migration; verdict / #133 / #135 / Red-never-VO2 unchanged; unplanned rides keep the standalone post-ride check-in. Production verified on the merge SHA.
- [x] **Batch 70 — Weekly-mix maintenance & dynamic rebalancing shipped** (PR #95, squash `7598b6f`, DECISIONS #143): the morning verdict now tracks Mark's weekly quality mix (VO2×1 / Sweet-Spot×1 / Zone-2×3, derived from his own plan — a recovery week reads `target=0`) as a **soft, readiness-gated quota**. New pure `services/weekly_mix.py` (`summarize_weekly_mix`) reports per bucket done/due/at-risk over the week's planned + completed bike rows (`PlannedWorkout.status=='completed'`; today's eased hard session stops counting as a scheduled slot). When an Amber/Red morning eases today's hard bike session the verdict either **re-patches** it to a sound later day this week — reusing the Batch 66 `plan_swap_first` swap engine, now with an opt-in `PROTECTED_WEEKDAYS={Mon,Fri}` guard so a hard bike never lands on Mark's Dumbbells/coffee days — or states plainly **"no VO2 this week — readiness gets the veto"**, appended to `planAdjustments`. `verdict.weeklyMix` is always attached (so the week view shows the mix even on Green), surfaced via `AnalysisOut.weeklyMix` + shared `weeklyMixSchema`; a reusable `WeeklyMixCard` renders done/target chips on the Home Today card and the `/delivery` Plan page. `PROMPT_VERSION` → `morning-analysis-v7-2026-07-09`. Advisory only — nothing auto-schedules; no migration (derived read-only accounting); Green/Amber/Red / #133 / #135 / Red-never-VO2 and the ≥2-day no-stack rule untouched; empty-day *insertion* of a make-up session is out of scope (needs Batch 71's editable quick-add) — the re-patch only trades with an existing easier bike day. CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `7598b6f`, web `/` + `/delivery` 200, auth-gated `GET /api/v1/daily-loop` 401 direct and via Vercel). Batch 213 / DECISIONS #291 closes a double-counting defect: a `swap_day` supersede gap could leave a superseded `skipped` `PlannedWorkout` row `is_active=true` alongside its replacement, and `summarize_weekly_mix` counted active rows rather than sessions, so a bucket's `target` could read one higher than the plan actually carries. `summarize_weekly_mix` now dedupes to one session per `workout_date` (the highest-version non-skipped row; a date where every row is skipped contributes nothing to `target`), and `swap_day` deactivates every active occupant on both the source and target dates rather than only the two rows chosen as swap partners.
- [x] **Batch 71 — Editable quick-add on the Week tab shipped** (PR #96, squash `b37e01d`, DECISIONS #144): tapping "+ Cycle / + Weights / + Flexibility" on `/delivery` used to always drop a hardcoded 45-min Zone-2 ride with no picker and no edit. A new per-category subtype catalog (`QUICK_ADD_CATALOG` in `services/plan_actions.py`) — cycle: endurance/sweet_spot/recovery; weights: maintenance/recovery; flexibility: mobility only — each carries a title, workout type, intensity target, default duration, and a `[min,max]` duration bound; `GET /api/v1/plan-actions/quick-add-options?category=` lists it, and `add_workout` / `POST /days/{date}/workouts` accept optional `subtype` + `durationMin` (`workout_for_selection` validates the duration against the chosen bound — 422 outside range — and sizes the bike warm-up/main/cool-down steps to sum to the chosen duration); omitting both preserves the exact prior hardcoded-default behaviour, so no existing caller regressed. A new `QuickAddSheet` (same `Sheet` pattern as `MoveWorkoutSheet`) replaces the instant-add buttons — tap a category, pick a subtype, edit the duration within its bound, submit. No migration; existing move/skip/swap flows unchanged; no per-interval workout editor (out of scope — the manual-override intensity dial + Batch 67's real structured workouts already cover that need). CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `b37e01d`, web `/` + `/delivery` 200, the new auth-gated `quick-add-options` endpoint 401 direct and via Vercel).
- [x] **Batch 72 — Chronic-REM coaching depth shipped** (PR #97, squash `92019ed`, DECISIONS #145): a persistent REM miss on the Batch 59 chronic-pattern card used to repeat the same two static lines. It now hands out a **focused window of two** from a new **ordered library of 12 REM-specific levers** (`services/rem_interventions.py`) — grounded in the sleep-protocol values (`bedtime`/`sealTargetTime`/`preCoolTemperatureC`/`coherenceBreathingTime`/`latestSnackTime`) or REM physiology — rotated deterministically from the ISO-Monday of the day (stable Mon–Sun, walking the whole library before repeating, a 6-week cycle) with **no persisted cursor and no migration**; a measured sleep driver biases the week toward its lever (thermal → cool-room, load → late-ride, stress → wind-down/offload). Wired into the `rem_sleep_pct` branch of `chronic_patterns._actions_for` only; `ChronicSuggestion` + shared `chronicSuggestionItemSchema` gain an optional `rotation` ({`periodLabel`,`shown`,`total`}); the shared `ChronicSuggestionsCard` shows a "Rotating focus — N of M levers this week, a fresh set next week" caption on Home and `/sleep`. No migration, no new endpoint, no Anthropic-boundary call (deterministic, fakeable without `ANTHROPIC_API_KEY`); Green/Amber/Red / #133 / #135 / Red-never-VO2 untouched (the Batch 59 read-only contract); no non-REM chronic suggestion changes (regression-guarded). CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `92019ed`, web `/` + `/sleep` 200, auth-gated `GET /api/v1/daily-loop` — now carrying `rotation` — 401 direct and via Vercel).
- [x] **Batch 73 — Editable quick-add on the Home Today card + legible edit-dial shipped** (PR #98, squash `72f92a8`, DECISIONS #146): Home now reuses the Batch 71 quick-add picker instead of instant-adding a fixed default — the Today-card `+ Cycle / + Weights / + Flexibility` buttons open the shared `QuickAddSheet`, fetch `quick-add-options`, and post `{category, subtype, durationMin}` through the existing `POST /api/v1/plan-actions/days/{date}/workouts` seam, so a 60-minute endurance/Z2 ride is one add on Home as well as Week. The existing workout edit dial stays a modest override seam (Duration 50-125, Intensity 50-120), but now shows those allowed ranges inline, clamps back to them on blur/submit, and benefits from a widened `apiFetch` detail formatter so FastAPI array-`detail` validation payloads render as useful messages instead of a generic `API error 422`. No migration, no backend contract change, and no change to workout-delivery adjustment math or the same-day override bounds; existing add/edit/swap/skip flows remain intact. CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `72f92a8`, web `/` 200, auth-gated `GET /api/v1/plan-actions/quick-add-options?category=cycle` 401 direct and via Vercel).
- [x] **Batch 74 — Home honours a skipped session + Remove for added workouts shipped** (PR #99, squash `427074e`, DECISIONS #147): Home now uses the same active-workout filter as Week — `daily_loop._planned_workouts` excludes `status='skipped'` — so a skipped session leaves the Today card and stays gone after reload. User-added workouts (`source='plan_action_add'`) now have a dedicated remove path instead of overloading Skip: `ExecutableCoachingService.remove_workout(...)` deletes any live intervals.icu event through the existing delivery rail, sets `is_active=false`, and records a `workout_removed` audit row, while coach-planned sessions keep the unchanged `status='skipped'` adherence semantics and audit trail. `DashboardPage.tsx` keys off `workout.source` and gives an added workout a first-class **Remove** action on Home, with planned workouts keeping Skip. No migration, no scheduler change, and no delivery-rail broadening beyond reusing the existing delete path. CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `427074e`, web `/` 200, and auth-gated `POST /api/v1/workout-delivery/planned-workouts/{id}/remove` 401 direct and via Vercel).
- [x] **Batch 77 — Structured workout builder + step-level editor shipped** (PR #102, squash `80ff8ba`, DECISIONS #150): Mark's spreadsheet builder (`Workout Structure for The App 10.07.26.xlsx`) now maps into the existing Batch 67 bike step grammar instead of a parallel workout model. A pure builder creates warm-up/cool-down ramps, optional Z2 lead-in, repeated interval pairs or a steady block, traced total duration, and a `delivery` flag; Week can add a custom bike workout (`customBike`) or structurally edit an existing bike row by versioning it on the same date. Indoor rides reconcile through the existing intervals.icu/Zwift rail; outdoor rides are stored with `delivery="outdoor"` and deliberately skipped by Zwift until Batch 78 owns Garmin/bike-computer delivery. No migration; no arbitrary graph editor; verdict / #133 / #135 / Red-never-VO2 unchanged. CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `80ff8ba`, web `/` + `/delivery` 200, and auth-gated structured-edit endpoint 401 direct and via Vercel).
- [x] **Batch 78 — Indoor/Outdoor delivery: outdoor rides to Garmin Connect shipped** (PR #103, squash `eb4d085`, DECISIONS #151): an outdoor ride now delivers to **Garmin Connect** (→ Mark's Edge) from the same Batch 67 IR the app builds for Zwift, while indoor rides keep the intervals.icu/Zwift rail unchanged. Two `/batch-start` calls: **direct Garmin upload** via `garminconnect`'s `upload_workout`/`schedule_workout` on the existing garth session (not intervals.icu's own Garmin sync) — synchronous, honest, isolated; and **a new `garmin_workout_deliveries` table** (migration `014`) rather than reusing `workout_delivery_proposals`, so the Garmin write path never touches the live Zwift-rail queries. Pure `services/garmin_workout_export.py::build_garmin_workout(ir, ftp_watts)` maps the IR → Garmin cycling-workout JSON (`power.zone` targets in watts from FTP; ramp→range, steady→band). Async `GarminWorkoutDeliveryService` uploads+schedules via `asyncio.to_thread`, keyed by user+date (survives Batch 77 re-versioning), idempotent per version, honest on failure (`failed` + `last_error`, retried, never silently dropped — #97), delete-first replace on edit. `ExecutableCoachingService.reconcile_deliveries` also reconciles outdoor rides to Garmin, isolated per workout — Garmin is only touched when the window holds an outdoor ride, so the indoor-only path is unchanged. The Week tab surfaces the delivery status (Sent to Garmin / failed). Garmin stays ingestion-direct (#27); verdict / #133 / #135 / Red-never-VO2 unchanged. CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `eb4d085`, web `/` + `/delivery` 200, auth-gated `GET /api/v1/plan-actions/schedule` 401 direct and via Vercel). **Deferred (live-use):** the Garmin device spot-check — an outdoor ride actually appearing on Mark's calendar/Edge with its targets.
- [x] **Batch 79 — Per-item Skip/Remove on the Week tab shipped** (PR #104, squash `12104ad`, DECISIONS #152): the Week tab's whole-day "Skip day" used to be the only way to drop a single workout — the exact trap Mark hit wanting to remove one added ride. Frontend-only: `WeekAheadPage.tsx`'s `WorkoutRow` now offers per-item **Skip** (any non-completed session) and **Remove** (only `source='plan_action_add'` sessions), reusing the exact Batch 74 endpoints Home already calls; whole-day action stays but is relabelled **Skip whole day**, no longer the only control. No migration; no backend change; verdict / #133 / #135 unchanged. CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `12104ad`, web `/` + `/delivery` 200, auth-gated `POST /api/v1/workout-delivery/planned-workouts/{id}/skip` and `.../remove` 401 direct and via Vercel).
- [x] **Batch 80 — "Was overriding the plan the right call?" deviation verdict shipped** (PR #105, squash `1598d12`, DECISIONS #153): when a completed ride diverged from the day's planned/delivered session, the post-workout read (`post_workout_analysis.py`) now renders an explicit, honest good-call/bad-call verdict — Mark's Q1a — grounded in the objective grade, never sycophantic. Backend-only: a pure `detect_ride_deviation(...)` runs in `assemble_context_packet` and attaches a deterministic `rideDeviation` block (reusing the Batch 68 delivered-vs-actual grade in `execution` as the anchor); it flags a divergence only when a bike session was actually planned/delivered and he didn't do it as prescribed — `skipped_and_rode` (bike workout `status='skipped'` but a ride completed) or `easier_than_planned`/`harder_than_planned` (every gradable work interval off target in the same direction; a real attempt lands ≥1 on target, so a fade is not flagged) — and never flags an approved coach-adjustment (`wasApprovedAdjustment`, Batch 68/69) or a no-plan `free_ride`. The packet carries the `kind`/`reason`, objective `signals`, planned-vs-actual summary, and `morningReadiness`, so the judgement is the prompt's; `SYSTEM_PROMPT` gains the deviation instruction (never soften a poor call into praise) and `PROMPT_VERSION` → `post-workout-analysis-v5-2026-07-11` (regenerates older reads). The verdict flows through the existing `output_markdown`, so no frontend/shared change, no migration; verdict / #133 / #135 / Red-never-VO2 unchanged. CI green in both push and PR-context waves; production verified on the merge SHA (Railway + Vercel same-origin health `1598d12`, web `/` + `/delivery` 200, auth-gated `GET /api/v1/daily-loop` 401 direct and via Vercel). **Deferred (live-use):** the deviation copy is a phone eyeball on the next genuinely diverged ride.
- [x] **v3 Batch 22** — hypothesis evaluation shipped (PR #25, #83): deterministic, advisory per-experiment evaluator (`services/experiment_evaluation.py`) reusing the Batch 17 slope/Pearson math; dispatches on the experiment `slug` to three pure DB-free evaluators — **gate** (collagen: consecutive age-adjusted-74+ night streak → gate met = `supported`), **correlation** (early_waking_0400: Pearson-rank overnight low °C / sleep-stress vs an `awake_sleep_sec` disruption proxy → strong = `supported`, none = `refuted`; alcohol/late-snack surfaced as an unmeasured-coverage gap), **group_compare** (recovery_week_disruption: recovery- vs build-week mean age-adjusted sleep from `plan_blocks.block_type` → recovery worse = `supported`) — each skipping below its #71 sample gate; maps to a `supported`/`refuted`/`inconclusive` **recommendation only** that never changes status (concluding stays the human-gated terminal `POST /…/status` action, #72); `GET /api/v1/experiments/{id}/evaluate` previews and never writes, `POST /…/evaluate/run` records an `experiment_evaluation` audit row in `analyses` idempotent per (experiment, subject date); new `/experiments` PWA tab evaluates each hypothesis and accepts a recommendation through the existing conclude path. No migration, no LLM, no new cron
- [x] **v3 Batch 23** — auto-generated handover-doc export shipped (PR #26, #84, the #13 capstone): deterministic `build_handover_packet` (pure, DB-free) composes the full retained state — KB (the six known sections in hand-doc order), current plan/block + upcoming workouts, `metric_baselines`, recent weekly/monthly reviews (Batch 20), seasonal year-on-year (Batch 21, reused), experiments + their latest deterministic evaluation (Batch 22, reused), strength brief (Batch 19) — with the data-quality rules echoed under `dataQualityGuardrails`; `render_handover_markdown` (pure, no model) renders the portable markdown handover doc so the export always works and faithfully reflects current state (the round-trip guarantee), surfacing L/R balance only as a rule; `HandoverService.run` polishes it through the Batch 20 Anthropic boundary (handover-specific system prompt), stored in `analyses` as `handover_export`, idempotent per day, fakeable without `ANTHROPIC_API_KEY`; `GET /api/v1/handover` previews + never writes (experiments listed with `seed=False`), `POST /…/run` generates + stores, `GET /…/export` downloads the deterministic markdown as a `text/markdown` attachment; `/handover` PWA tab with deterministic preview + client-side download + generate-narrative. **This was the final v3 batch — the v1→v3 roadmap is now complete.** No migration, no new cron
- [x] **Batch 90 — Post-mobility read accuracy shipped** (PR #115, squash `43d4507`, DECISIONS #163): the mobility packet now supplies authoritative `subjectWeekday`, a 14-day actual-plan horizon, overlapping holiday windows, and per-workout `insideHolidayWindow`/`isLive`, so a holiday-skipped VO2 session cannot be cited as live. `mobilityBaseline` frames Mark's observed daily mobility as his baseline habit (cycling `weeklyRhythm` is not a mobility budget), and the prompt keeps its one light next step within mobility while preserving `advisoryOnly`/`neverFeedsRecoveryDecision`. The packet also gains `trainingSchedule`; the dead `analysis_rules` lookup is repaired across mobility/walk/strength/ride using the seeded data-quality + coaching-protocol sections, and authoritative weekdays are supplied across morning and all post-session reads. Prompt versions bumped. No migration, KB re-seed, frontend/shared change, verdict/delivery change, or #133/#135/Red-never-VO2 change. Production verified on the merge SHA; the next real post-mobility wording eyeball remains live-use verification.
- [x] **Batch 97 — Passive brief generation: notify-when-ready + staged loader shipped** (`0310cd6` + docs closeout, DECISIONS #170): the morning check-in no longer blocks on the LLM. `PUT /api/v1/daily-loop/{date}/manual-entry` still saves through the existing manual-entry seam, but for **today** it now queues a FastAPI `BackgroundTasks` job that reuses `ExecutableCoachingService.regenerate_after_morning_checkin(...)` off-request, then sends a one-per-day `brief-ready-{date}` push targeting `/brief` through the existing `NudgeAlertService` transport. `CheckInPage.tsx` swaps the blocking spinner for an immediate acknowledgement plus a timed three-stage waiting card (syncing overnight data → reading morning → writing brief), polls the normal daily-loop snapshot as the no-push fallback, and flips to **View brief** once the brief lands. No migration, no new API shape, no verdict / #133 / #135 / Red-never-VO2 change; Batch 85's downgrade-only / never-touch-an-approved-ride guardrails are preserved because the background task still calls the same regeneration service. GitHub Actions run `29210486906` passed all 7 jobs; production verified on implementation SHA `0310cd6` on Railway + Vercel same-origin health, web `/check-in` + `/brief` 200, and unauthenticated daily-loop 401 via Vercel. The real ready-push-on-device proof remains live-use verification, and Batch 99 is still the focused-client iOS deep-link follow-on.
- [x] **Batch 98 — Rest-day / holiday-aware morning verdict shipped** (PR #120, squash `a0e133d`, DECISIONS #171): the morning packet now exposes deterministic `restDay` context from `HolidayPauseService.get_windows(...)`, with a non-empty all-`skipped` plan as the fallback. The existing Green/Amber/Red floors still classify recovery, but rest days are explicitly `dayType=rest`; skipped/paused sessions are excluded from live VO2 and cannot trigger proceed/soften guidance, swap-first, eased-ride actions, hard-prior-day easing copy, or weekly-mix shortfall/re-patch prose. `SYSTEM_PROMPT` frames the colour as recovery on a rest day and bans narrating a skipped/holiday session as live; `PROMPT_VERSION` → `morning-analysis-v13-2026-07-12`. Backend packet/prompt only; no migration, frontend/shared change, or #133/#135/Red-never-VO2 change. Both final CI waves passed all seven jobs (backend 813/813) plus Vercel preview; production verified on the merge SHA via Railway + Vercel same-origin health, web `/` + `/brief` 200, and unauthenticated daily-loop 401 direct/proxied. The next genuine rest-day wording check remains deferred to live use.
- [x] **Batch 99 — iOS notification deep-link shipped** (PR #121, squash `5f2e02e`, DECISIONS #172): warm notification taps no longer depend on `WindowClient.navigate()`, which is a no-op on iOS PWAs. `sw.ts` now normalizes the payload URL and `postMessage`s it to the focused client through a shared helper, and a new app-shell `PushNavigationController` inside `BrowserRouter` listens on `navigator.serviceWorker.message` and routes the target through `react-router`; cold-start taps still use `openWindow(...)`. Existing payload builders already carried the intended deep-links and remain unchanged (`/check-in` for good-morning, `/brief` for brief-ready, `/` for verdict). Frontend + push-payload only; no migration, backend endpoint change, or verdict / #133 / #135 / Red-never-VO2 change. GitHub CI passed both push and PR-context waves plus the Vercel preview; production verified on the merge SHA via Railway + Vercel same-origin health, web `/` + `/check-in` 200, and unauthenticated same-origin daily-loop 401. The real handset tap with the PWA already open remains a live-use verification.
- [x] **Batch 104 — Right-surface placement shipped** (PR #125, squash `0b4027e`, DECISIONS #177): Climate is now a live-only room/fan surface, so the retrospective overnight chart no longer renders there and instead lives only on Sleep's Last night view, with Climate keeping a lightweight handoff back to Sleep. The rolling walking-base and breathwork summaries are no longer embedded in the Today workout card; Trends now carries a compact walking-base strip, while Sleep Tonight carries the breathwork rhythm context next to the sleep projection. Frontend-only, no API/shared-schema/migration or verdict change. Production verified on the merge SHA via Railway + Vercel same-origin health, web `/` 200, and unauthenticated same-origin daily-loop 401.
- [x] **Batch 125 — Resolve the Sleep ⇄ Climate overlap shipped** (PR #151, squash `5582957`, DECISIONS #203): keeps the Batch 104 split rather than folding Climate back into Sleep. Climate remains the canonical live room + fan-control surface and stays a primary tab; Sleep keeps the retrospective overnight story and wind-down context. The duplicated 4-stat bedroom block is removed from Sleep Tonight, replaced with one concise live summary plus a direct handoff to Climate, while Climate's own copy now makes clear that it owns the live read and Sleep owns the overnight chart. Frontend-only, no API/shared-schema/migration or verdict change; production verified on the merge SHA via Railway + Vercel same-origin health, web `/`, `/sleep`, and `/environment` 200, and unauthenticated same-origin daily-loop 401.
- [x] **Batch 126 — Right-size Week for a daily glance shipped** (PR #152, squash `d4c1a0b`, DECISIONS #204): keeps Week as a primary read-first surface for Mark while moving the organiser one layer down for Craig-as-admin. `WeekAheadPage` now matches the nav label with a **Week** header, leads with compact **This week** and **Coming up** summaries plus per-day rows and done/to-do totals, and hides the existing move/add/build/skip/remove/reset/restructure rail behind an explicit admin-only **Edit week** tab. Frontend-only, no API/shared-schema/migration or verdict change; production verified on the merge SHA via Railway + Vercel same-origin health, web `/` and `/delivery` 200, and unauthenticated same-origin plan-actions schedule 401.
- [x] **Batch 133 — Week shows what he actually did shipped** (PR #160, squash `32d9f6d`, DECISIONS #212): Week's payload boundary now includes a read-only per-day `activities` array on both the plan-schedule and week-ahead shapes (`activityKind`, `name`, `durationMin`, `startUtc`), sourced from already-synced `Activity` rows with no new ingestion or migration. `PlanActionService.schedule(...)` and `WorkoutDeliveryService.list_week_ahead(...)` classify those rows into the same four kinds the rest of the app uses, and suppress a same-kind activity when a completed planned workout already represents that day/category, so Week truth does not double-count a completed planned ride as both a done row and a `+ Ride` chip. `WeekAheadPage` renders the surviving unplanned activity as a lightweight muted kind+duration chip on the day in both the read-first Week glance and the admin edit view, so a walked holiday/rest day no longer reads as blank. Advisory/read-only only; no verdict/delivery/scheduler change. Production verified on the merge SHA via Railway + Vercel same-origin health, web `/` 200, and unauthenticated same-origin `GET /api/v1/plan-actions/schedule?days=7` 401 direct and proxied.
- [x] **Batch 134 — Climate/bedroom subsystem resumes on the last holiday day shipped** (PR #161, squash `709e72e`, DECISIONS #213): the holiday seam now deliberately carries two truths instead of overloading one. Inclusive `holiday.isActive` still describes the holiday day and the away night just gone, while new end-exclusive `holiday.awayTonight` describes whether tonight's bedroom/climate subsystem should stay dormant. `holiday_pause.py` adds `holiday_windows_away_overnight(...)` / `overnight_away_window_for_date(...)`, `DailyLoopService` computes both windows, `HolidayStateOut` plus the shared schema document `awayTonight`, and the overnight gates (`run_fan_control`, the thermal half of `run_evening_monitoring_alerts`, `run_evening_sleep_nudge`) now resume on `end_date` while remaining dormant on `end_date-1`. Climate, Home Tonight/Bedroom, Sleep Tonight, and the `protect-sleep` suppression now key off `awayTonight`; Sleep Last night/history, the morning thermal review gate, and holiday rest-day semantics intentionally stay on inclusive `isActive`. No migration, no change to plan-rest semantics, and no Green/Amber/Red / #133 / #135 / Red-never-VO2 change. Production verified on the merge SHA via Railway + Vercel same-origin health, web `/`, `/environment`, and `/sleep` 200, and unauthenticated `GET /api/v1/daily-loop` 401 direct and proxied.
- [x] **Batch 105 — Holiday-aware environment shipped** (PR #126, squash `08187fe`, DECISIONS #178): an unresumed holiday window covering the profile-local date is the private app's away signal. Evening sleep nudges skip that profile, monitoring keeps the independent Garmin/Hive/weather freshness guardian but disables its thermal branch, and the overnight fan pass exits before temperature reads, Dreo I/O, or `fan_state_readings` persistence. Batch 98 retrospective packets and the active-only scheduler guard share one date-window seam; early resume restores normal environment behavior immediately. Backend-only, no migration/API/shared/frontend or threshold/verdict change. Both final CI waves and post-merge `main` CI passed all 7 jobs; production health matched the merge SHA, the first live fan pass logged `holiday_away` with no tick, and the scheduled thermal branch skipped without a new alert. The implementation landed after the 20:00 sleep-nudge slot, so the next genuine holiday-evening fire remains live-use verification rather than a manufactured production action.
- [x] **Batch 109 — Holiday-aware Home & Sleep surfaces shipped** (PR #130, squash `443d19b`, DECISIONS #182): Batch 105's away-state now reaches the frontend through a minimal `/api/v1/daily-loop` `holiday { isActive, activeWindow }` payload, and the same flag keeps the evening bedroom-prep surfaces honest while Mark is away. Home's `Tonight` and `Bedroom` sections stay visible but go dormant with a Holiday handoff + resume date during an active window, Sleep's `Tonight` tab collapses to the same away-state instead of rendering prep/climate guidance, and the Home evening `Protect tonight's sleep` CTA is suppressed while away so the action strip cannot contradict the dormant surfaces. Frontend plus payload flag only, no migration or scheduler/verdict/fan-threshold change. Both final CI waves passed all 7 jobs plus the Vercel preview; production verified on Railway + Vercel same-origin health at the merge SHA, web `/` + `/sleep` + `/holiday` 200, and unauthenticated `/api/v1/daily-loop` 401 direct and via Vercel. The authenticated holiday-date UI eyeball remains deferred to live use because the protected preview review could only be taken as far as the login route without a live session.
- [x] **Post-roadmap — world-class UI/UX redesign shipped** (PR #35, squash merge `dea04da`, DECISIONS #90): a full screen-by-screen redesign of the PWA so it looks professional, is simple for Mark, and visibly serves his original requirements. A real markdown renderer (`components/Markdown.tsx`) so the AI verdict's **bold headlines** + tables render; the **Metrics-vs-Baselines table** (§4) surfaced from the already-computed `context_packet.metricsVsBaselines` (additive `daily_loop.py` serializer + shared schema, no migration) and rendered with ✔/⚠; bottom nav cut 10→4 tabs (Home/Plan/Trends/More) + desktop nav fixed; Home rebuilt read-first with the check-in split to `/check-in`; Plan shows the whole week incl. strength (today lit by verdict); Trends got recharts charts; every screen de-jargoned. Presentation-layer only — no backend coaching logic, no new endpoints, no migration.
- [x] **Post-roadmap daily-flow loop Batches 24-26 shipped** (DECISIONS #90-92): Home now follows the day phase from data state, same-day workout approval can deliver or manually override the sleep-adjusted session through the existing intervals.icu rail, and the post-ride card captures Mark's RPE / legs / feel / niggles as an activity-linked `manual_entries` row. Post-workout analysis context includes that `postRideCheckIn` and regenerates when the latest stored analysis predates the subjective input, while morning verdict reads stay isolated to date-level manual entries.
- [x] **Batch 28 — age-comparison axis + merged last-night table shipped** (PR #42, squash `0738c2a`, DECISIONS #98): shows Mark, on Home, how last night sits against both his own normal **and** the typical person his age — one glanceable card, no new Garmin call, no migration. `services/age_norms.py` encodes static sex×decade population norms for VO₂max / RHR / overnight HRV (privacy-safe, ~50th-pct guides) and `build_age_comparison` classifies each metric **direction-aware** (`good`/`neutral`/`warn`; a RHR *below* average reads green). Garmin fitness age is read from the already-synced `daily_metrics.raw_payload['max_metrics_vo2'][0].generic.fitnessAge` (computed server-side, no longer surfaced directly since the merged-table design made a standalone banner redundant). The age axis is merged with the existing `metricsVsBaselines` read into a single `MetricComparisonTable` embedded inside the 'Last night's sleep' card, replacing the REM/Deep/SpO₂ stat grid; comparison columns are difference-forward (verdict + numeric delta, `in range` / `N above/below`; `—` where a frame is absent). `AgeComparisonCard` deleted. Frontend-only after the backend additions; Green/Amber/Red verdict untouched. *(Batch 35 later folded the baseline range into this table as a muted sub-line, tinted last night's value by band, dropped the separate 'vs your normal' column, and retired the standalone `/baselines` page + `MetricsBaselineTable`.)*
- [x] **Batch 27 — bedroom fan control (Dreo air-circulator) shipped** (PR #41, squash `9f09e52`, DECISIONS #95-97): closes the loop from the Hive thermal read to a physical response. A server-side `DreoFanClient` (`pydreo_community`, mirrors the Hive boundary — env creds + cached-token-with-password-fallback, secret-safe; the **mode-before-speed** rule #95) drives Mark's `DR-HPF008S`; a pure decision core (`services/fan_control.py`: `loop_phase` + `decide_fan_action`) maps the live indoor temp onto a bounded fan target against the Batch 9 sleep-disruption thresholds (on 19.5 / off 19.0 hysteresis; ladder 19.5→3 / 20→5 / 21→7, capped 7), and `scheduler.run_fan_control` (15-min interval; overnight 21:30–08:30 + an 08:30–09:00 wind-down off; idle/no-cloud by day) reconciles only the difference — idempotent, degrading gracefully when creds/cloud/temp are absent (#96). A `Profile.fan_auto_enabled` master switch (migration `010`, default true) gates the loop; `routers/fan.py` adds `PUT /api/v1/fan/auto` (preference) + `POST /api/v1/fan/command` (manual drive, takes control = auto-off **only on success**). **Batch 100 extends this to multi-fan truth without changing the overnight control contract** (PR #122, merge `0e60d5f`): `thermalState.fans` is now a per-fan list keyed by Dreo serial + device label/model, manual commands target a specific `fanId`, and the auto-target fan stays pinned to `DREO_DEVICE_SN` (or the first controllable fan when unset) even if another fan is manually selected. The daily-loop fan read is now a **best-effort live Dreo inventory/state merge**: the auto-target fan still carries the existing computed overnight intent (`describe_fan_intent`, including the concrete next-on time), while the rest of the list carries live Dreo state (speed, preset mode, oscillation); if Dreo is unavailable the payload falls back to the old single synthetic bedroom-fan intent so Home/Sleep still load. Production closeout verified Railway + Vercel same-origin health on the merge SHA, web `/` + `/sleep` 200, auth-gated daily-loop 401 direct/proxied, and a live Dreo-account eyeball of 3 controllable fans with one pinned auto-target. Needs `DREO_USERNAME`/`DREO_PASSWORD` in Railway to actuate.
- [x] **Batches 101 + 102 — Climate tab and presentation polish shipped** (PR #123, squash `1bd2ac6`, DECISIONS #174-175): the room/fan surface now has a dedicated top-level `Climate` tab at `/environment`, with legacy `/bedroom` retired into it, while Sleep keeps only the concise thermal summary plus an `Open Climate` handoff and Home's compact bedroom detail also routes there. On top of that, Home's top lockup now uses a coach-like personal status line instead of a bare greeting, and the shared `SleepPrepBody` says what Tonight is based on so far — personalized training/driver/room evidence when present, or an explicit fallback note when the app is still on the default routine. Frontend-only, no migration or backend endpoint change. Production closeout verified Railway + Vercel same-origin health on the merge SHA, web `/environment` + `/sleep` 200, and auth-gated daily-loop 401 direct/proxied.
- [x] **Batch 30 — Home day controls + rearrangeable week plan shipped** (PR #45, squash `263460f`, DECISIONS #100): adds the `plan-actions` schedule/action boundary over real `planned_workouts`, day labels for cycle/weights/flexibility/rest/mixed, Home day-level add/skip/actual controls while preserving per-workout Today-card actions, and a live rearrangeable Plan page with add/move/skip/rest-day swap-in controls. Production smoke verified the implementation SHA on Railway + Vercel same-origin health, web `/`, and the new plan-actions route auth gate.
- [x] **Batch 31 — Overnight temperature × fan × sleep chart shipped** (PR #46, squash `d13d05c`, DECISIONS #101): makes the Batch 27 fan autopilot legible. New `fan_state_readings` time series (migration `011`) writes one idempotent tick per overnight `run_fan_control` fire across every branch — `apply`/`hold`/`auto_off`/`no_data`/`unreachable`/`winddown` — so chart gaps are explained, not blank; the fan decision logic itself is untouched. A pure `services/bedroom_overnight.py` + `routers/bedroom.py` `GET /api/v1/bedroom/overnight` is a read-only night-window join of temperature + fan + the night's sleep hypnogram (from `sleep.raw_payload['sleepLevels']`), defaulting to the last completed night with a pager, kept off `/api/v1/daily-loop`. `/bedroom` gets a recharts dual-axis `BedroomOvernightChart` (temp line + fan-speed step, 19.5/20.0 °C threshold lines, sleep overlay, muted degraded spans, night pager, empty state) plus a one-line Home glance. Production smoke verified the implementation SHA on Railway + Vercel same-origin health, web `/`, and the new bedroom-overnight route auth gate.
- [x] **Batch 32 — Plan page tap-to-move day picker shipped** (PR #48, squash `5d7804f`, DECISIONS #103): replaces the Plan page's fragmented relocation UI (three forward-only `Move <date>` buttons plus a separate rest-day swap-in panel) with one reusable mobile-first `MoveWorkoutSheet` bottom sheet per workout. The visible plan window widens 7→14 days so sessions can move into next week without a separate calendar; the picker lists each visible day with weekday/date, current contents, a Today marker, and the current day disabled, then calls the existing workout-delivery `swap` route so move-vs-swap still resolves server-side. Frontend-only: no new endpoint, no migration. Production smoke verified the merge SHA on Railway + Vercel same-origin health, web `/`, and an auth-gated `swap` route `401` direct and via the Vercel rewrite.
- [x] **Batch 33 — Bedroom overnight temperature verdict shipped** (PR #49, squash `8389985`, DECISIONS #104): extends the existing Batch 31 overnight summary with `warning_minutes` (>=19.5 °C), `critical_minutes` (>=20.0 °C), and a pure `room_verdict` classifier (`green` / `amber` / `red`) gated by `RED_CRITICAL_MINUTES=60`, then carries those fields through the existing `GET /api/v1/bedroom/overnight` response and shared schema with no new table, endpoint, or cloud call. Home's overnight glance and the `/bedroom` chart header now show a verdict badge using the app's existing verdict colour system but room-specific labels (`Green` / `Amber` / `Red`). Production smoke verified the merge SHA on Railway + Vercel same-origin health, web `/`, and the auth-gated bedroom-overnight route `401` direct and via the Vercel rewrite.
- [x] **Batch 34 — Bedroom temperature × sleep correlation shipped** (PR #50, squash `43cdf3a`, DECISIONS #105): extends the existing Batch 17 driver-correlation read and Batch 22 `early_waking_0400` evaluator with four bedroom-derived keys from the Batch 31 series (`bedroom_warning_minutes`, `bedroom_critical_minutes`, `bedroom_fan_ran_minutes`, `bedroom_peak_fan_speed`), keyed by wake-morning sleep date. Bedroom driver correlations carry a deterministic grouped-mean `summary` sentence so the output reads as advisory evidence rather than just a Pearson coefficient. Missing bedroom data remains `None`; there is no new stats engine, table, endpoint, migration, cron/cloud call, or automatic fan-threshold tuning. Production smoke verified the merge SHA on Railway + Vercel same-origin health, web `/`, and the auth-gated `insights/drivers` route `401` direct and via the Vercel rewrite.
- [x] **Batch 35 — Last night as the single morning hub shipped** (PR #54, squash `a93644b`, DECISIONS #106): folds the baseline range into the Home `MetricComparisonTable` — last night's value is tinted by its direction-aware in/out-of-band tone with the `lower–upper` range as a muted sub-line — and drops the separate 'vs your normal' column (back to 3 columns), so the standalone `/baselines` page is **retired**: `pages/BaselinesPage.tsx`, its `App.tsx` route + lazy import, and `components/MetricsBaselineTable.tsx` are deleted, with `MetricBaselineRow` + `formatBaseline` moved into `MetricComparisonTable.tsx`. The retrospective `OvernightGlance` (room verdict badge + indoor range) moves into `SleepSnapshotCard`; the evening `BedroomSummaryCard` keeps tonight's live fan/bedroom read and the outdoor overnight-low stat. Partially reverses Batch 28's kept `/baselines` link (#98). Frontend-only, no backend change, no migration. Production smoke verified the merge SHA on Railway + Vercel same-origin health and web `/`.
- [x] **Batch 36 — Unified Today card shipped** (PR #56, squash `3087d7a`, DECISIONS #107): recomposes Home's Today surface into one day card with the verdict shown once, per-workout rows scoped to their own action state, and a day footer for add/view-week/skip/actual controls. No endpoint, payload, mutation, backend, or migration change. Production smoke verified Railway + Vercel same-origin health, web `/`, and the auth-gated daily-loop route.
- [x] **Batch 37 — Collapse-not-remove Home sections shipped** (PR #57, squash `f9da1ba`, DECISIONS #109): Home now renders the full section superset every load, with one data-state-derived section expanded and the rest collapsed-but-present with summaries; the clock can only reorder evening prep sections, never add/hide sections. `CollapsibleSection`, `homeSections`, and the refactored `DashboardPage` replace the old phase-branch disappearance model. Frontend-only, no backend/payload/migration change. Production smoke verified Railway + Vercel same-origin health, web `/`, and the auth-gated daily-loop route.
- [x] **Batch 40 — Post-flexibility/mobility analysis shipped** (PR #58, squash `9a05176`, DECISIONS #110): adds a Batch-8-style post-session path for Garmin mobility activities using a name-based selector (`"mobility"` in activity name, never broad `other`; yoga excluded), a lean HR-vs-resting/consistency/planned-session/check-in packet, a mobility-coach Anthropic boundary, idempotent `analyses.analysis_type='post_flexibility'` storage keyed by `activity_id`, scheduler wiring after ride analysis, `postFlexibilityAnalyses` in `/api/v1/daily-loop`, shared schema support, a Home "Flexibility read" card, and a dry-run/commit backfill runner for the historical mobility routine. Advisory only: no power/FTP/zones/cadence/stamina/PC/TE/time-series and no Green/Amber/Red or recovery impact. No migration. Production smoke verified merge SHA `9a05176` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 41 — Walking integration shipped** (PR #59, squash `d9b5a69`, DECISIONS #111): adds a deterministic walking brief (`services/walking_brief.py`, `GET /api/v1/walking-brief`, `walkingBrief` on `/api/v1/daily-loop`), advisory active-recovery walk volume in the morning packet (`classificationImpact: none`), and a threshold-gated deliberate-walk post-session path (`analysis_type='post_walk'`) using a lean HR/pace packet with HR-zone distribution and no power/FTP keys. The hourly Garmin poll runs the walk pass after ride + flexibility analysis, Home shows a "Walking base" panel plus "Walk read" cards, and `walk_analysis_backfill.py --since ... [--commit]` handles historical qualifying walks. No migration. Production smoke verified merge SHA `d9b5a69` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/walking-brief` direct and via Vercel.
- [x] **Batch 43 — Post-strength analysis shipped** (PR #61, squash `29e9d49`, DECISIONS #113): adds the per-session strength read as the direct counterpart to Batch 40, reusing the existing `is_strength_activity` selector (Batch 19, via `exclude_from_recovery`, #49/#80 — no new classifier) and Batch 19's `compute_strength_rollup` for consistency. New `services/post_strength_analysis.py` assembles a lean HR-vs-resting/consistency/planned-session/check-in packet (since Batch 288, heart rate is read only against his own range for the same workout — resting HR left the packet) (no power/FTP/cadence/stamina/PC/TE/zones/time-series), runs through a strength-coach Anthropic boundary, and stores idempotent `analyses.analysis_type='post_strength'` keyed by `activity_id`. The hourly Garmin poll runs the strength pass after ride + flexibility, `postStrengthAnalyses` surfaces on `/api/v1/daily-loop` with shared schema support, Home shows a "Strength read" advisory card, and `strength_analysis_backfill.py --since ... [--commit]` handles the historical backlog. Advisory only — never feeds Green/Amber/Red or recovery; the Batch 19 rollup brief is unchanged and complementary. No migration. Production smoke verified merge SHA `29e9d49` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 42 — Breathwork integration shipped** (PR #60, squash `743770f`, DECISIONS #112): adds a deterministic breathwork consistency brief (`services/breathwork_brief.py`, `GET /api/v1/breathwork-brief`, `breathworkBrief` on `/api/v1/daily-loop`) plus a pure `should_recommend_breathwork(signal)` verdict-lever that appends a breathwork suggestion to `planAdjustments` only on a Red verdict, recovery-low readiness, or unbalanced/low HRV, never changing the Green/Amber/Red classification or feeding recovery math. Home renders a compact "Breathwork rhythm" line in the Today section. No per-session LLM analysis, no HRV-correlation engine, no migration. Production smoke verified merge SHA `743770f` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/breathwork-brief` direct and via Vercel.
- [x] **Batch 44 — Interval-resolved ride analysis shipped** (PR #63, squash `432e6b4`, DECISIONS #114): fixes the accuracy bug Mark named — the post-ride read judged a structured ride by its blended whole-ride average power (or its name). New pure `services/ride_intervals.py` segments the stored per-second trace (#93) on the planned IR's interval boundaries (`build_structured_workout_ir`, Batch 12.1 — no new Garmin call) and grades each **work** interval on its own %FTP target (NP/%FTP/zone/adherence/power-fade/HR-drift), describing but never grading warm-up/recovery/cool-down. `assemble_context_packet` carries `plannedWorkoutIr` + `intervals` + an `execution` summary (whole-ride average kept but relabelled context), the `SYSTEM_PROMPT`/`outputRules` grade the work intervals, and `PROMPT_VERSION` → `post-workout-analysis-v2-2026-07-03` with a prompt-version-aware `_analysis_is_current` regeneration. Free/outdoor rides (no IR) fall back to the whole-ride + zone-histogram read. Optional Home "Interval execution" table (daily-loop `intervals`/`execution` + `rideIntervalSchema`); one-off `ride_analysis_backfill.py`. Recovery isolation preserved — narrative + grading only, Green/Amber/Red untouched; no migration. Production smoke verified merge SHA `432e6b4` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 145 — Executed-boundary interval grading shipped** (PR #172, squash `d28743c`, DECISIONS #224): Garmin activity summaries do not contain lap boundaries, so cycling sync now captures the separate `get_activity_splits` payload inside the existing `activities.raw_summary` JSONB (no migration). Segmentation prefers credible one-lap-per-step boundaries. Garmin/Zwift imports in both the canonical sample and Mark's affected 2026-07-23 ride expose only one whole-ride lap, however, so a fail-closed 5-second target-power alignment recovers executed steps only when it fits the known structured target sequence within 8 %FTP RMSE and materially beats the planned clock; otherwise the Batch 44 planned-duration path remains unchanged. Each interval/execution packet records `actual_laps`, `actual_trace`, or `planned_durations`, and prompt version v8 marks old reads stale. The affected 2×15-minute plateaus resolve to ~249.5/249.6 W instead of blending in the 170 W recovery; verdict/recovery logic is untouched. Branch, PR, and post-merge CI passed; production served the exact merge SHA through Railway and Vercel.
- [x] **Batch 147 — Per-interval workout editor shipped** (PR #174, squash `cb666de`, DECISIONS #226): the bike source grammar gains an additive primary interval block with reps plus independent work/rest duration, absolute %FTP, and cadence. A pure mapper round-trips native or legacy sessions while preserving warm-up/cool-down/primer steps, and deterministic scale/Sweet Spot/Z2 presets feed a mobile Today-card Current-vs-Change-to editor. Approval versions the planned row and reuses the existing proposal → approve → intervals.icu/Zwift rail; zero-rest Z2 emits one continuous work step, rest cadence reaches ZWO, legacy pattern expansion is unchanged, and Red-never-VO2 remains hard. No migration or verdict/prompt change. Both CI waves and Vercel preview passed; production verified on the merge SHA through Railway and Vercel.
- [x] **Batch 263 — Whole-workout interval editing shipped** (PR #294, merge `0530b25`, DECISIONS #334): exact sibling blocks are edited as one logical set while distinct blocks stay fixed; main-stimulus selection is power-first with a stable source-order tie-break, so both split VO₂ sets and short neuromuscular work are reachable. Source expansion, editor validation and shared schema use the same 10-second / 200%-FTP envelope. Labels, summary and prescription-bearing title are derived after mutation, while duration-aware classification keeps short 185% efforts under an endurance purpose. The 8 Sep v2 title/labels/summary were repaired in place with the expanded dose proved unchanged. No migration or prompt-version change; both CI waves, Vercel preview, post-merge CI and exact-SHA production smokes passed.
- [x] **Batch 265 — Plan periodisation audit shipped** (PR #297, merge `6982e69`, DECISIONS #336): one deterministic audit compares reviewed/imported week types with the canonical 2121 sequence, names missing recovery in rider terms and measures long build runs. Import warnings remain advisory and support durable reviewed acknowledgements. Sunday `weekAhead.periodisation` carries the full-sequence audit into weekly review v8, including the focus week's exact position inside a long build run; it never changes the deterministic verdict or mutates a plan. The canonical tail is week 12 consolidation → week 13 taper across generation, seed context and UI, while `atBlockBoundary` now keys on final sequence position 13 rather than the phase word. Mark's active training-plan KB was versioned v1→v2 after an exact-source/content assertion; current plan/workout rows were not re-cut. No migration; review artifacts are unfiltered, so the prompt bump withdrew nothing and required no historical regeneration. Exact-SHA production and the real PN2 week-6 audit were verified.
- [x] **Batch 148 — Factual training-week grounding shipped** (PR #175, squash `8e249c5`, DECISIONS #227): one read-only calendar-week record joins the final active plan, explicit workout-change audits, Garmin execution, and proved activity-to-plan matches. Morning and weekly-review prompts use it for accumulated-week claims and treat the knowledge-base schedule as a nominal routine only; only activities are execution truth, and recommendation attribution is not inferred. Morning v15 / reviews v4 invalidate stale narratives. No migration, shared-schema, verdict, or safety-gate change. Both CI waves, Vercel preview, post-merge main CI, and exact-SHA Railway/Vercel production checks passed.
- [x] **Batch 45 — Proactive push + fan-reconciled nudges shipped** (PR #65, squash `0d6ad9f`, DECISIONS #115): the morning verdict and every ride/strength/flexibility/walk post-workout read now push when generated, reusing the existing notification rail and `analyses`-tag idempotency so each verdict pushes once per profile/day and each analysis once per activity. Breathwork still has no per-session push. Evening thermal nudges now defer to the Batch 27 fan autopilot when armed and escalate a single "check the fan" alert only when the room is warm and the fan cannot cope; fan decision logic, Green/Amber/Red, and recovery isolation are untouched. No migration. Production smoke verified merge SHA `0d6ad9f` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 46 — Evening sleep projection shipped** (PR #66, squash `5bf9940`, DECISIONS #116): adds a pure deterministic `services/sleep_projection.py` core and optional `sleepProjection` daily-loop field so Home's Tonight section can personalise the static wind-down protocol from today's training load/timing, Mark's measured sleep drivers, bedroom/weather context, and fan-auto state. It is qualitative only (`routine` / `watch` / `protect`), degrades to the plain protocol on rest/insufficient-history days, and never writes `analyses`, predicts a numeric sleep score, changes Green/Amber/Red, or tunes fan thresholds. Shared schema support and Home rendering are included; the optional evening push/audit row and post-workout "impact tonight" line remain deferred. No migration. Production smoke verified merge SHA `5bf9940` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 48 — Explicit daily/block loop model shipped** (PR #68, squash `d9060a1`, DECISIONS #118; final-position correction in Batch 265 / #336): makes "the loop" a first-class object — a pure `services/daily_loop_state.py` model + orchestration seam (`describe_loop_state`, "where is Mark + what's next"), mirrored by a generalised frontend `useDailyPhase`. Generalises the cycling-shaped phase (`post_ride` → `post_training` off *any* ride/strength/flexibility/walk read, so a non-ride day advances instead of being stuck `pre_ride`) and adds a first-class evening `wind_down` phase in place of the 20:00 clock reorder; classifies the active plan block (build/recovery/taper/consolidation/transition), with sequence position 13 as the explicit end-of-block boundary regardless of phase label. The daily-loop payload gains a read-only `loopState { dayPhase, blockPhase, nextAction, atBlockBoundary }` (derived from post-session counts + planned workouts + the profile-local clock + a new `_active_block` query); the frontend prefers the server stage with a local fallback + live-clock `wind_down` overlay, and `homeSections` uses a `hasRide`-aware `primarySection` (non-ride reads lead the Today card; `wind_down` leads Tonight). Scope chosen at `/batch-start` was **model + frontend, no rewire** — the shipped Batch 45–47 wiring is left untouched (can adopt the seam later). Behaviour-preserving beyond those two intended generalisations; no verdict/fan/analysis-engine change, no new coaching logic, no migration, `loopState` optional in the shared schema so pre-48 cached payloads still parse. Production smoke verified merge SHA `d9060a1` on Railway + Vercel same-origin health, web `/`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 53 — Branded verdict, hero & login shipped** (PR #74, squash `c84945e`, DECISIONS #123): brings the generated CheckMark mark into the running app through the shared `Logomark`, makes `VerdictHero` the branded daily heartbeat on the Batch 52 surface system, elevates the login splash, adds the mark to the mobile/desktop top-bar lockups, and promotes Home's Next strip into a full-width primary action band. Presentation-only: no verdict logic, daily-loop payload, endpoint, auth flow, migration, or rebrand change. Production smoke verified merge SHA `c84945e` on Railway + Vercel same-origin health, web `/` and `/login`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 54 — Home hierarchy & calm density shipped** (PR #75, squash `8fb90a2`, DECISIONS #124): turns Home into a curated brief without changing the data model or daily-loop contract. A new pure `splitPrimaryDetail` keeps the existing lead/action-override section prominent while the rest recede under a quiet "More detail" grouping through `CollapsibleSection` `variant="secondary"`; the session-card action cluster collapses to one primary + one secondary + a dropdown overflow; the greeting/date lockup compacts so `VerdictHero` sits higher; collapsed summaries truncate on a word boundary via `truncateWords`; and section expand gets a subtle `framer-motion` enter animation that honours reduced-motion preferences. Presentation/interaction only — no payload, endpoint, auth, or migration change, and the one-expanded model, evening float, and Batch 51 desktop lanes are preserved. Production smoke verified merge SHA `8fb90a2` on Railway + Vercel same-origin health, web `/` and `/login`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batch 55 — Screen polish & states shipped** (PR #76, squash `aa2c7e0`, DECISIONS #125): finishes the four-batch front-end premium pass by applying the Batch 52 system to Check-in, Sleep, and Week, and adding a shared on-brand `EmptyState`/`ErrorState`/`OfflineNotice` in place of the generic "please try again" cards. `MetricComparisonTable`'s mostly-empty "vs your age" column folds into a per-row descriptor shown only where an age norm exists; `CheckInPage` moves from five scattered save buttons to one unified "Save check-in" action over the same endpoints; `SleepPrepBody`'s evidence disclosure and `WeekAheadPage`'s instructional card are visually lightened. Presentation only — no data, endpoint, analysis-engine, or migration change, and no nav/IA change. Production smoke verified merge SHA `aa2c7e0` on Railway + Vercel same-origin health, web `/` and `/login`, and auth-gated `GET /api/v1/daily-loop` direct and via Vercel.
- [x] **Batches 153–156 — Four-part full-app review shipped** (PRs #182–#185; DECISIONS #233–#236): diagnose-only code/engine-hotspot, data/security, coaching-integrity, and live UX reviews now form one current evidence set. Each report ranks material findings and assigns provisional remediation stubs without silently folding fixes into the audit. Batch 156 closes the programme with all 15 routes captured in both themes against production data plus focused state/viewport evidence; its lead open issue is the broken production Coach-memory contract (`holiday_windows` outside the shared section enum). No product behavior, verdict, prompt, plan, migration, or runtime configuration changed in the review programme.
- [x] **Batch 158 — Delivery-rail atomicity & observability shipped** (PR #187, squash `bf7474b`, DECISIONS #238): `commit=False` is transaction-owner-safe on cloud failure; replacement pointers advance only after intervals.icu success; delivered IR id/version is the reconciliation fingerprint; interval edits and generic re-syncs preserve durable retry intent without duplicate creates; malformed/missing-FTP bike rows persist structured failures while expected no-ops remain row-free. No migration or verdict/prompt/safety-rule change. Branch, PR, and post-merge main CI passed; production served exact SHA `bf7474b` through Railway and Vercel.
- [x] **Batch 159 — Completed-session reads shipped** (PR #188, squash `5aaa594`, DECISIONS #239): cycle/strength/mobility/deliberate-walk generators share completion and planned-workout linkage; migration `022` adds activity-scoped persisted generation state and backfills existing supported reads; the owned Week lookup exposes explicit absent/generating/failed/ready states and selects only supported post-session types; prompt plus input currentness now governs strength/mobility/walk and handover regeneration. Branch, PR-context, and post-merge main CI passed all seven jobs; Railway and Vercel production served the exact merge SHA.

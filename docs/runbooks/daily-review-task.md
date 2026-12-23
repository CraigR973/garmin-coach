# The daily review's scheduled task (Batch 391, Decision #513)

The daily reviewer runs on Craig's Claude Pro plan as a Claude Code scheduled task. Every
day at 21:30 London it follows `docs/agent-commands/loop-review.md`: it reads the day
through the app's private feed, checks it, and files findings in the queue. It is in
**shadow mode** and cannot authorise a release. The separate fix task can pick up
triaged technical items. Craig sees the preceding week's findings in Sunday's
19:00 London digest, before that evening's review.

Craig chose 21:30 London, Sonnet 5.5 and one shared token. He confirmed the personal
notice to Mark and receipt of the 6, 13 and 20 Dec digests. The reviewer already exists.
Use the setup below only as a configuration reference. Never start a test or rerun.

## Read back a natural run

- Check the owning Pro account's privacy controls and both usage meters before and
  after a natural run. Note meter resets, promotions, interactive sessions and all
  other scheduled tasks separately. The noon fix and API-triggered proposals share
  the plan. A rounded zero difference cannot prove zero use.
- Compare the scheduled task history, session tool calls and HTTP results against
  stored events. A scheduler success can conceal denied writes. Do not copy private
  tool output or session text into a report. Check for notifications separately.
  Under Decision 532 also check for any progress message, temporary file or final
  prose. Compare feedSeconds in the single final line with the first daily feed
  response through report acceptance. HTTP logs approximate these server times.
  Record total task duration separately when available. A null duration is unknown.
- From 22 Dec 2026 (Decision 531), check the one daily-review row in job_runs
  for the London date. Inspect expected and actual counts, pending
  triage and skips. Ignore missing reports before 22 Dec. Degraded means at least
  one check failed. Missing means no accepted report, including a possible permission
  block. Never manufacture a receipt to fill a gap.
- On Sunday check the digest job's sent and parts counts against the actual emails.
  Verify the numbered parts, safe action labels, jobs, nightly backup, daily proof
  check and age of the weekly restore proof. Verify ci_checked, ci_failed_deployments
  (failed attempts with a proven host) and ci_incomplete against the CI section.
  An accepted send cannot prove receipt.

## Verifying failed CI in production

Use the same seven London days as the digest. Read the repository's main CI pushes
and dispatches, including earlier attempts. The check searches runs created from
31 days before the week to its end to cover reruns and boundary crossings. It
reports a failed attempt when the later of its completion and a successful
production deployment of that exact commit falls in the week. A fresh deployment
can bring an earlier failure back into scope. A rollback to a commit whose runs
predate that search needs a separate manual history check.

For [12 Dec](https://github.com/CraigR973/garmin-coach/actions/runs/48969461468),
inspect both GitHub deployment histories on `3c14310024ac`. Railway succeeded at
11:35:54 UTC and became inactive at 11:40:44. Vercel succeeded at 11:36:39.
CI failed at 11:41:53. A green retry or a newer live commit cannot erase that.
These records establish deployment, not the duration of service or impact on Mark.

An incomplete check needs inspection of the failed runs and the missing host or
status history. Include both providers even if one succeeded. Check bot IDs and
environments after a provider rename. A timeout, inaccessible history or cancelled
run must not produce an all-clear. Never send a test digest to verify the check.

## Cloud monitoring and incident response (Decision #533)

Three public routes on Railway read the job ledger on each request, so no scheduler
tick is needed. Each answers only `{"status":"ok"}` or `{"status":"alert"}` with
`Cache-Control: no-store`, and 503 with `alert` when the database cannot answer
within 10 seconds. None of them writes a job row or feeds the ship lane's rollback
watch; the jobs check keeps its own rules.

| Route under `/api/v1/health` | Alert means |
|---|---|
| `/review` | The London evening's daily-review receipt is bad, or still missing at 22:15. On Sunday this covers the pattern pass. |
| `/digest` | Sunday's digest is failed, partial or missing CI evidence, or still missing at 20:15. |
| `/monitoring` | Either route has had no UptimeRobot request for 30 minutes. Only GitHub reads it. |

- **Review:** only a receipt started that evening, from 21:30 to London midnight,
  counts. It must have succeeded with all seven totals equal to their expected
  counts, no pending triage, skips or blocks, at most 30 packets, and `weekly` 1 on
  Sundays and 0 otherwise. A bad receipt alerts at once. Before 21:30 the previous
  evening's result stands. Obligations start with 22 Dec 2026.
- **Digest:** only a run started from 19:00 that Sunday counts. It must have
  succeeded with `sent` equal to `parts` (above zero), `ci_incomplete` 0, and
  `ci_checked` and `ci_failed_deployments` present. A failed deployment reported in
  the digest is a finding, not an alert; a quiet week may check no CI at all.
  Obligations start with 27 Dec 2026.
- **An alert stays until the next good cycle.** A degraded receipt cannot be
  overwritten, and a later good cycle clears the alert without repairing history.
  A late result inside the same evening recovers it, possibly between two polls and
  with no email.
- **Absent means unknown.** Read the task's runs on the owning account (provider
  rejection, usage limit, refused write) before anything else. Never start a run or
  resubmit to clear an alert. A digest can crash after sending and leave no row:
  check the inbox before thinking about a resend, which needs Craig.
- **Poll silence:** check both monitors are enabled, keep their URLs and keyword
  condition, alert only Craig's verified email, and appear in Railway's HTTP logs.
  The poll clock is the one worker's memory, matched on a user agent containing
  `UptimeRobot`; the watchdog's own requests never refresh it, and every restart
  grants 30 minutes. Revisit this before adding workers or replicas.
- **Limits:** a user agent can be imitated, a down monitor polls less often, GitHub's
  schedule can miss many hours, and losing UptimeRobot and GitHub together goes
  unnoticed. Neither polling nor a dashboard incident proves an email arrived.

The production watchdog's second step (`scripts/check_review_monitor.py`) reads all
three routes, runs even when the first step fails, and fails the run on anything
but `ok`, so GitHub emails Craig. The ship lane's watch never imports it.

### The UptimeRobot monitors (Craig's account)

Two keyword monitors beside the existing jobs monitor, `Garmin Coach review` and
`Garmin Coach digest` (added 23 Dec), each on the Railway URL
(`https://api-production-e2bc7.up.railway.app/api/v1/health/review` and
`.../health/digest`): keyword `"status":"ok"`, case-insensitive like the jobs
monitor, an incident when it is missing, every 5 minutes, Craig's verified email
as the only contact with no delay and no repeats. A deploy can cause a brief
alert.

## Setting it up (Craig's steps)

Never paste the token into a chat, a commit or a PR.

**A. Make the token.** In Terminal on the Mac:

```bash
openssl rand -hex 32
```

Copy the 64 characters it prints.

**B. Railway.** On the `api` service, open **Variables** and add two variables with the
**same** value:

- `OPS_FEED_READ_TOKEN`
- `OPS_FEED_WRITE_TOKEN`

Press **Deploy** if Railway shows the changes as waiting. The feed then answers 401 to
anyone without the token, where it answered 404 before.

**C. The scheduled task.** At claude.ai, under **Code**, open **Scheduled tasks** and create
a new one:

1. **Repository:** `CraigR973/garmin-coach`, on `main`.
2. **Environment:** create a new environment named `garmin-coach-review`:
   - **Network access:** **Limited**. Keep **Allow package managers** ticked.
   - **Allowed domains:** `api-production-e2bc7.up.railway.app`
   - **Network secrets → Add:**
     - **Secret type:** Bearer
     - **Allowed websites:** `api-production-e2bc7.up.railway.app`
     - **Header name:** `Authorization`
     - **Prefix:** `Bearer`
     - **Value:** the token from A
   - **Environment variables:** none.
3. **Connectors:** remove any that are listed. The task needs none.
4. **Prompt:** `Follow docs/agent-commands/loop-review.md exactly. Shadow mode: change nothing.`
5. **Model:** **Sonnet 5.5**, chosen in the prompt box's model selector.
6. **Schedule:** custom, with the cron `CRON_TZ=Europe/London 30 21 * * *`.
7. Save it.

**D. Personal notice.** Craig confirmed this on 22 Dec. Do not send another notice.
Keep the account's model improvement option off. No repository MCP connector should
be present on main. Remove all connected tools in the scheduled task configuration.
The host secret cannot distinguish the reviewer from other authorised writers.

## Changing it later

- **New token:** change both Railway variables and the network secret's value together.
- **Pause the reviewer:** disable the scheduled task. Nothing in the app depends on it.

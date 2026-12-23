# Cloud monitoring for the daily review and Sunday digest

23 Dec 2026 · Batch 391 · High · Released 23 Dec in [PR #491](https://github.com/CraigR973/garmin-coach/pull/491) (`d9db6033`, Decision #533)

Keep Claude responsible for judgement. Let UptimeRobot ask Railway whether each due result is complete. GitHub provides a slower second check. Craig alone receives operational alerts. Batch 391 stays open.

```text
Claude review     Sunday email job
       ↘          ↙
         Job ledger
             ↑
   Railway reads on request
       ↑             ↑
  UptimeRobot      GitHub
   about 5 min    irregular
       ↓             ↓
        Craig by email

Existing jobs check → automatic rollback
```

## What was verified

- Current main, Railway and the Vercel API proxy agreed on ee800366 on 23 Dec. Both database checks passed and both jobs responses were clear. The API runs on one Railway replica with a single server process.
- [Scheduled task history](https://claude.ai/code/routines) showed 25 successful reviewer starts from 28 Nov through 22 Dec, including 24 from 29 Nov. The earlier assessment found denied writes under green badges. The 22 Dec ledger has one success at 21:34:59 London. All seven actual and expected totals agree. Pending, skipped and blocked are zero. The [22 Dec assessment](../reviews/daily-review-2026-12-22.md) measured 150 seconds of HTTP activity. A fresh Railway log check confirms 19 requests spanning 150.02 seconds, including nine packet requests, three filings, three triages and one accepted report. Neither the instantaneous ledger write nor the model's 1,500 seconds measures the full session.
- Four Sunday jobs from 29 Nov to 20 Dec each recorded one successful submission around 19:00. Craig confirmed receipt on 6, 13 and 20 Dec. These older jobs have no part total or CI counters. The first Sunday under the revised contract is 27 Dec. The 19:00 digest cannot cover the later 21:30 pattern pass.
- [GitHub history](https://github.com/CraigR973/garmin-coach/actions/workflows/watchdog.yml) recorded 62 scheduled runs in 24 complete UTC days from 29 Nov through 22 Dec, against 1,152 slots. 56 succeeded and six failed. The median creation gap was 7h 51m, maximum 25h 47m. Recorded start and creation times matched to the second. [GitHub documents delays and dropped events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). These timestamps cannot establish the internal cause.
- Railway showed 157 requests identifying as UptimeRobot to the existing jobs check between 23:24 on 22 Dec and 10:00 on 23 Dec. All returned 200. Median gap 305 seconds, maximum under 307 seconds. This establishes recent polling only. Decision 511 records a separate test monitor email on 24 Nov. The dashboard currently requires sign-in. Verify the current keyword, contact, enablement, spare capacity and alert history privately.

A synthetic replay of the current ship watch with a clear baseline passed when the daily report was absent. It returned a revert decision after two polls for a degraded daily receipt and separately for a failed digest. An outage confined to a separate mock route passed. Only readiness and jobs were read. No live workflow was invoked. Repeat this proof against the actual new routes after implementation.

## Approved checks

Two public, read-only, uncached health routes. Return only a fixed healthy or alert status. Return unavailable on query failure. No identifiers, causes, timestamps, counts, payloads or credentials. Use bounded indexed reads of job records. No writes, migration, new credential, new scheduler, hosted service or Claude integration. No dependency on the app scheduler running.

1. **Review** checks the latest due London day from 22 Dec. Use the 21:30 start and 22:15 deadline. A definitive bad report can alert earlier. Require one successful receipt, valid non-negative integer counters, seven matching totals, no skips, blocks, over-limit packets or pending triage. Validate the Sunday pattern flag separately in this same check. One absent Sunday review raises one incident covering both omissions. Preserve Sunday's result in the private ledger for separate assessment. A Monday success cannot retroactively prove Sunday.
2. **Digest** checks the latest due Sunday from 27 Dec. Use the 19:00 start and 20:15 deadline. Reject skipped, failed, malformed, partial and incomplete CI results. All numbered parts must have been accepted, with a positive part count and complete CI counters. A quiet week may have zero CI attempts. A verified failed deployment belongs in the digest and does not itself mean the check failed. A send followed by a crash can leave no receipt. Investigate before any resend.

Use London calendar boundaries on both clock changes. Keep a due failure visible across midnight, through restarts, until genuine late success in the allowed window or a later successful scheduled cycle. Never retry work. A late finish can recover before the next poll. Retain its timestamp for retrospective verification. An immutable degraded daily receipt cannot be overwritten. The weekly pass is self-reported. No totals prove judgement, every page or every conversation.

## Alerting and isolation

- Add two [free keyword monitors](https://help.uptimerobot.com/en/articles/11604710-who-should-use-uptimerobot-s-free-plan) on Railway, requiring the healthy marker. Use only Craig's verified email with down and recovery notifications, no repeats. At five-minute intervals that is about 576 additional GETs per day. No new subscription or model calls. Existing compute, database and email quotas still apply. [Extended outages can delay recovery checks](https://help.uptimerobot.com/en/articles/11360876-what-is-a-monitoring-interval-in-uptimerobot). A deployment can cause a transient alert. A full outage can affect several monitors at once.
- Add a separate step only to the scheduled production watchdog workflow, using a separate script. Check the two results and a third status for recent external polls. Keep the existing rollback function, its script, the jobs response, the ship workflow, deny list and rules unchanged. Do not insert new job failures. The old watchdog already reads all recent failed or degraded job rows, including these two. Two consecutive new problems can revert a loop release. This existing exposure remains. Guarantee isolation for the new signals only.
- For the third status keep just the last apparent UptimeRobot request time per route in memory. Allow 30 minutes after process start or last poll. GitHub checks must never refresh these clocks. This detects a silent monitor at the next GitHub execution. A user agent can be imitated, repeated deployments restart grace, and an extended incident can slow polls. This is a warning about missing traffic, never proof of alert delivery. Coordinate setup with release to avoid false alarms. Confirm actual routing and receipt separately. A simultaneous UptimeRobot and GitHub outage remains blind.
- Avoid extra application emails for the same incident. Existing Gmail digest and job-failure mail remain. GitHub and existing alerts may overlap. Keep all operational notices away from Mark. Verify actual alert receipt from a natural incident or separately approved benign test. No intentional production fault or test email under this plan.

A Railway timer alone would fail with the scheduler. GitHub alone missed most slots. Adding checks to the existing jobs response would expand automatic rollback. A new external service adds account management. A monitor API token would strengthen poll verification at the cost of a new credential. None is proposed.

## Allowance and acceptance

[Anthropic's scheduled tasks](https://code.claude.com/docs/en/routines) run in the cloud and share [Pro limits](https://support.claude.com/en/articles/11145838-use-claude-code-with-your-pro-max-or-ultra-plan) with interactive use. A rejection can occur before any request reaches Railway. Classify an absent report as unknown unless the provider independently records a reason. Never transfer login material to Railway.

The [status line](https://code.claude.com/docs/en/statusline) can expose usage after the first response. The [Analytics API](https://platform.claude.com/docs/en/manage-claude/claude-code-analytics-api) excludes Pro subscription usage. [Telemetry](https://code.claude.com/docs/en/monitoring-usage) offers token and duration measures. None establishes a reliable per-task allowance delta from before the run. Do not export private session data.

- Both shared meters were checked on the morning of 23 Dec with promotional capacity active. This background reading cannot be attributed to a run. Capture both meters around isolated natural runs, flag resets, concurrent activity and whole-percent rounding.
- Reviewer history shows no rejection. The fix history has seven successes, three setup failures and one spend-limit error on 16 Dec. The API proposal history has one synthetic success on 21 Dec. Interactive use remains separate and unattributed. Record workload and timings separately for each when observable.
- Both Mac observations remain active with no last run, due 23 Dec at 21:10 and 27 Dec at 19:10 London. Preserve both. Check the later Sunday pattern pass independently. Confirm inbox receipt of each numbered part separately from successful submission. Leave the first-suggestion monitor alone.
- Before release exercise both DST changes, Sunday ordering, malformed and missing evidence, deployment gaps, late and recovered cycles, stale polls and unchanged rollback inputs with synthetic fixtures. Require all local gates, both CI waves on the exact commit and both deployed paths. Verify monitor configuration, sustained polling and real receipt separately. Record decisions and evidence through the documentation PR. Keep 391.3–391.6 open pending genuine coverage, privacy, digest and allowance evidence.

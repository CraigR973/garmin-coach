# Daily self-review assessment, 22 Dec 2026

Batch 391 remains open. High tier under the batch-start model map (Opus or GPT-5.5). The task itself uses Sonnet 5.5 High. Assessment against main at `b2ffecb4`, served by both production hosts with ready database checks. No evaluation calls, production writes or task starts. The account privacy change was separately authorised.

## Evidence

The [scheduled task history](https://claude.ai/code/routines) and 23 session transcripts from 29 Nov to 21 Dec show 23 starts and 23 scheduler successes. There were no missing slots, rejected starts or terminal scheduler failures. The 22 Dec review was not yet due. The first 12 starts displayed 21:37 London, then 11 displayed 21:32. The final message came a median 2m 09s after the start of the displayed minute, range 1m 37s to 3m 57s. The start is only precise to the minute. Do not use the model's duration estimates.

- On 29 and 30 Nov the reviewer filed eight entries. Outside the window, 28 Nov also reached the feed according to its session. Filing was blocked.
- On 1–7 Dec the permission classifier blocked the write every night. The sessions reported 4, 2, 1, 2, 9, 4 and 5 potential faults respectively and two Sunday suggestions. There are no matching nightly filings. These are candidates, not confirmed unique faults. The issues described as misses in the 1 and 2 Dec status notes were detected. The outputs and packets support both.
- On 8–21 Dec there were 14 consecutive nights with 64 filings. Individual command errors on 11, 13 and 21 Dec did not prevent filing. All 72 nightly entries across the assessment have evidence, references, a lane, rationale, proposed action and confidence. The 65 faults and seven suggestions exclude the separately filed daytime technical issue on 12 Dec.
- All four Sundays included a pattern pass. The first used an eight-day fallback. The 6 Dec suggestions were blocked. Each Sunday evening review comes after the 19:00 digest.
- Available production HTTP history for 15–21 Dec matched 24 of 25 eligible packet appearances, covering all 21 distinct reads. The skipped repeat on 16 Dec was checked the previous night. The 8 Dec feed enumeration matches 16 stored chat messages, while the reviewer reported six. That discrepancy leaves individual coverage unproved.

## Acceptance on production before the local changes

| Phase | Finding | Remaining work |
|---|---|---|
| 391.1 | [Provider rules](https://code.claude.com/docs/en/routines) and [environment controls](https://code.claude.com/docs/en/cloud-environments) checked on 22 Dec. | Pro supports scheduled tasks in preview. Schedule, GitHub and scoped API triggers are distinct. The minimum recurring interval is hourly. There are 30 combined manual, re-arm and API starts per task per hour and separate account limits. Subscription usage is shared. |
| 391.2 | One active daily reviewer at 21:30, versioned instructions, Limited network, API host plus package defaults, one host secret, no connectors, setup script or environment variables. | The local MCP file is ignored and absent from main throughout this window. The premise that it was committed was incorrect. December's GMT display does not prove the summer offset. |
| 391.3 | Genuine work on 23 nights. The 29 Nov review missed a standing comparison rule. | Account for every eligible answer and read, explicit skips and all 14 floors. The feed omits flexibility reads, with none seen here. The new owner-thread exclusions postdate the last reviewed run. |
| 391.4 | Seven nights could not file. No evidence of reviewer pushes, PRs, direct database access, deployment or messages to Mark. The separate fix workflow is not reviewer activity. | Reconcile blocked candidates privately. Enforce evidence-only storage and counts-only completion. Two early summaries contained figures. Later quoted output fragments survived the numeric guard in summaries and proposals. Session summaries also included private detail. Account notifications on 29 Nov and 1–7 Dec exceeded the session-only rule. Account privacy setting subsequently checked and changed with approval. |
| 391.5 | Craig confirmed receipt on 6, 13 and 20 Dec. Each job at 19:00 London recorded one successful send with 8, 16 and 34 findings respectively. | The digest names at most 12 entries and omits the proposed action. It aggregates healthy jobs and omits deployed red CI. It shows backup and offsite proof. The daily drill verifies the weekly proof. Align the remaining specification with Decision 513 and the current restore design. |
| 391.6 | Runtime and independent sample recorded. Craig chose to stay on Pro. The fix task had three setup errors and one spend-limit rejection. The proposal task had one synthetic success. Neither is a review run. | Shared meters gave one isolated scheduled review window, with no visible weekly movement at whole-percent precision. Full historical per-run percentages are unavailable. Measure before and after natural runs, separating the fix, proposal and interactive use, resets and holiday promotion. |
| 391.7 | Craig confirmed on 22 Dec that he told Mark about AI review of his chats. | Complete. |
| 391.8 | The 9 Dec go is recorded in Decision 529. Batch 393 closed and 392 shipped. | Plan choice settled separately. No subscription change. |

## Independent sample

Checked 24 filed fault claims across dates, surfaces and confidence levels against the original output and applicable stored packet, chat, timestamp or source rule. Counted claims rather than unique causes. The same fault on two dates is two checks. A later fix, queue status or model statement was never sufficient evidence.

| Result | Checks |
|---|---|
| 20 supported | Two first-night baseline discrepancies, one timer mix-up, two overnight ranges, two later baseline discrepancies, two chat contradictions, three internal terms, three blanket range claims, one zone contradiction, two expired windows, one mixed weekly baseline and one premature retrospective claim. |
| Two false positives | The 20 and 21 Dec cooling claims were consistent with the low-temperature alternative in the credit rule and the explicit output instruction. The proposed wording is a separate question. |
| Two unresolved | The 10 Dec wind wording and 21 Dec chat scope each had a plausible alternative reading. |
| Two additional suggestion premises supported | A repeated question and a later recurring display issue were independently evidenced. |

That is 20 of 24 fault claims supported, or 22 of 26 with suggestions. This judgement sample cannot establish recall or a population accuracy rate.

## Safeguards released on 22 Dec

Craig separately approved release in [PR #487](https://github.com/CraigR973/garmin-coach/pull/487). The [push](https://github.com/CraigR973/garmin-coach/actions/runs/51113300895) and [PR](https://github.com/CraigR973/garmin-coach/actions/runs/51113400357) each passed all seven applicable jobs on `06ec9092`. The loop-only check was inapplicable. The preview passed. The squash merge `212f9a08` contained the same tree. No coaching prompt version, migration, credential, scheduler or fix-lane change.

Railway and the Vercel proxy served the merged SHA with ready database checks, healthy jobs and 401 on the protected daily loop, coach messages and feed. The new report endpoint changed from 404 to 405 on GET, allowing only POST. No report was submitted. Authenticated read-only calls to Railway returned 200 for the feed and 422 for conflicting or invalid periods. The error omitted the invalid parameter. The web root and login returned 200.

A local read-only replay against production records matched all six input counts on 21 Dec. Reconstructing the 6, 13 and 20 Dec digests included all 8, 16 and 34 findings, respectively. Each fit one relay message and covered all 26 scheduled jobs and the backup checks. This verifies composition only. Expect 20 and 21 Dec to show missing in the first revised digest because reports began after those dates.

- The server builds the summary, fingerprint, reference and action from codes and a recent feed event. Only private evidence accepts prose. Validation and filing responses omit supplied text. Legacy summaries and proposals are never quoted in the digest. Old rows and sessions remain unchanged.
- Daily counts cover the 26 hours to 21:30 London. The feed now includes flexibility reads. It pages across tied timestamps and selects typed columns with a packet-presence flag instead of transferring full packets in bulk. The instructions cover all 14 floors, automatic answers, overlapping windows and the alternative cooling rule.
- One immutable count report per London day goes into the existing job log. Before 21:30 it is refused. Counts for reads, non-empty packets, chats, assistant turns, ratings, check-ins and persisted findings are compared with the database. Skips, blocks, pending triage, a packet overrun or a missing Sunday pass degrade the result. The Sunday digest marks days without a report after a 45-minute grace period. Days before rollout in the first week will also show missing.
- The digest names all new findings and their action, or shows an unrecorded action for legacy or incomplete data. It includes each job, absent jobs, the nightly backup, daily proof check and age of the weekly offsite proof. Parts are numbered above the 5,000-character relay limit. A failed part fails the job. The digest still states that deployed red CI is unverified.

## Remaining live evidence

1. Observe the next natural review and the Sunday pattern pass after the 27 Dec digest. Compare actual packet requests, messages, triage, count receipts and session outputs with the feed. Totals cannot prove judgement, the identity of every checked answer or every policy check. The shared host credential cannot distinguish the writer or prevent other Claude tools from notifying. Review actual sessions.
2. All 27 blocked fault candidates and two suggestions are accounted for by night privately. The two previously described as misses have supporting evidence. A repeated walk, related subsequent fixes and one unsupported source complaint make bulk replay inappropriate. No queue changes were made. Unresolved cases need individual corroboration before any action.
3. Check actual sends and receipt of the revised digest including any numbered parts. Link deployed versions to trusted CI outcomes before marking 391.5 complete. Do not infer this from a healthy API or a green current branch.
4. Isolate both [allowance meters](https://claude.ai/settings/usage) around natural reviews, fixes and proposals, separating interactive activity, resets and promotions. Historical per-run attribution remains unavailable. [Monthly API credit](https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans) offsets only eligible costs actually incurred.

The current task, provider checks, personal notice and plan choice are evidenced (391.1, 391.2, 391.7 and 391.8). Daily coverage, shadow compliance, digest scope and allowance share remain open (391.3–391.6). No close-out, forced run, scheduled-task change or backfill.

## Local verification

All 5,255 local tests passed. The API suite passed 4,455 tests against a disposable Postgres 17 cluster, including both restore tests after adding the missing PostgreSQL client tools to the test path. The web and shared suites passed 735 and 65 tests respectively on Node 24. The production web build, lint, formatting and typing passed. There were 92 API warnings, including two unawaited mocks in notification tests, and nine web lint warnings. No web interface changed. The feed uses selected columns and a database-side packet check for bulk reads. No paid tests or live sends.

## First natural report after PR #487

The 22 Dec session started in the 21:32 minute and finished at 21:35:01 London.
The 19 HTTP calls covered two feed reads, nine packet reads for three distinct
packets, one queue listing, three filings, three triages and one successful report.
The feed and job counts matched for three reads, three packets, 14 chat turns
including seven answers, three check-ins and zero ratings. No pending triage,
skips or blocks. These counts cannot establish the quality of each check.

No notification or external change was seen. Three progress messages, explanatory
final prose and a temporary response file breached the session rules. The reported
1,500 seconds was inconsistent with 150 seconds between the first feed and report
HTTP records. Decision 532 now specifies the server timestamps and a single line.
Actual compliance needs another natural session.

The observer woke at 21:32:12. The first reading at 21:33:45 was already during
the review, with 5% session and 17% weekly usage. At 21:38:34 the readings were
6% and 17%. Concurrent interactive sessions and the temporary promotion prevent
attribution. The noon fix and previous evening's proposal were outside that
interval. No manual run was used. Repeat with an earlier observer on 23 Dec.

## Failed deployments

A read-only replay using the existing GitHub access for the seven days to
13 Dec at 19:00 UTC found 15 main CI attempts and one failure deployed to both
hosts. [The 12 Dec dispatch](https://github.com/CraigR973/garmin-coach/actions/runs/48969461468)
failed after Railway and Vercel recorded success for the same full commit.
The seven days to 22 Dec at 22:30 UTC had eight attempts and no matching failures.
These were historical lookups. No email was sent. Verify the real 27 Dec digest
and its receipt separately from the later Sunday pattern review.

## Release of the follow-up

[PR #489](https://github.com/CraigR973/garmin-coach/pull/489) shipped at `d0a686fc`.
Craig approved updating es-toolkit to 1.53.1 and postcss-selector-parser to 6.1.6
after the dependency audit blocked both CI waves. No advisory exception was added.
The delivery test now uses the date of its fixture. The real reminder threshold
is unchanged. The HTTP test resolves its route before replacing the clock.

All 4,479 API tests passed against disposable Postgres. All 735 web tests and
65 shared tests passed. A local check-in test initially timed out while other
suites were running. The full repeat used the original timeout and assertions.
The frozen install, audit, API checks, web build and lint passed. There were nine
web lint warnings. The overnight chart rendered with synthetic data at 360 px.
[Push CI](https://github.com/CraigR973/garmin-coach/actions/runs/51194075072) and
[PR CI](https://github.com/CraigR973/garmin-coach/actions/runs/51194086585)
each passed all seven applicable checks at `a1d86553`.

Railway and the Vercel proxy served the merged commit with healthy database
checks. Private routes rejected unauthenticated reads. The web entry and login
routes loaded. Railway rendered the 12 Dec failure against both hosts and a clean comparison week from real GitHub histories. No digest was sent by this verification.

Keep 391.3–391.6 open. Check the 23 Dec session, silent output and actual
coverage against the feed. Compare the account meters before and after the
review, separating other usage and promotion effects. On 27 Dec check the
digest's CI counters, content and receipt of every part. Verify the subsequent
Sunday pattern review separately. The reviewer was neither started nor rerun.

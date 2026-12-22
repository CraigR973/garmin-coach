# Daily self-review assessment, 22 Dec 2026

Batch 391 remains open. High tier under the batch-start model map (Opus or GPT-5.5). The task itself uses Sonnet 5.5 High. Assessment against main at `b2ffecb4`, served by both production hosts with ready database checks. No evaluation calls, live writes or task starts.

## Evidence

The [scheduled task history](https://claude.ai/code/routines) and 23 session transcripts from 29 Nov to 21 Dec show 23 starts and 23 scheduler successes. There were no missing slots, rejected starts or terminal scheduler failures. The 22 Dec review was not yet due. The first 12 starts displayed 21:37 London, then 11 displayed 21:32. The final message came a median 2m 08s after the start of the displayed minute, range 1m 37s to 3m 57s. The start is only precise to the minute. Do not use the model's duration estimates.

- On 29 and 30 Nov the reviewer filed eight entries. Outside the window, 28 Nov also reached the feed according to its session. Filing was blocked.
- On 1–7 Dec the permission classifier blocked the write every night. The sessions reported 4, 2, 1, 2, 9, 4 and 5 potential faults respectively and two Sunday suggestions. There are no matching nightly filings. These are candidates, not confirmed unique faults. The issues described as misses in the 1 and 2 Dec status notes were detected. The outputs and packets support both.
- On 8–21 Dec there were 14 consecutive nights with 64 filings. Individual command errors on 11, 13 and 21 Dec did not prevent filing. All 72 nightly entries across the assessment have evidence, references, a lane, rationale, proposed action and confidence. The 65 faults and seven suggestions exclude the separately filed daytime technical issue on 12 Dec.
- All four Sundays included a pattern pass. The first used an eight-day fallback. The 6 Dec suggestions were blocked. Each Sunday evening review comes after the 19:00 digest.
- Available production HTTP history for 15–21 Dec matched 24 of 25 eligible packet appearances, covering all 21 distinct reads. The skipped repeat on 16 Dec was checked the previous night. The 8 Dec feed enumeration matches 16 stored chat messages, while the reviewer reported six. That discrepancy leaves individual coverage unproved.

## Acceptance

| Phase | Finding | Remaining work |
|---|---|---|
| 391.1 | [Provider rules](https://code.claude.com/docs/en/routines) and [environment controls](https://code.claude.com/docs/en/cloud-environments) checked on 22 Dec. | Pro supports scheduled tasks in preview. Schedule, GitHub and scoped API triggers are distinct. The minimum recurring interval is hourly. There are 30 combined manual, re-arm and API starts per task per hour and separate account limits. Subscription usage is shared. |
| 391.2 | One active daily reviewer at 21:30, versioned instructions, Limited network, API host plus package defaults, one host secret, no connectors, setup script or environment variables. | The local MCP file is ignored and absent from main throughout this window. The premise that it was committed was incorrect. December's GMT display does not prove the summer offset. |
| 391.3 | Genuine work on 23 nights. The 29 Nov review missed a standing comparison rule. | Account for every eligible answer and read, explicit skips and all 14 floors. The feed omits flexibility reads, with none seen here. The new owner-thread exclusions postdate the last reviewed run. |
| 391.4 | Seven nights could not file. No evidence of reviewer pushes, PRs, direct database access, deployment or messages to Mark. The separate fix workflow is not reviewer activity. | Reconcile blocked candidates privately. Enforce evidence-only storage and counts-only completion. Two early summaries contained figures. Later quoted output fragments survived the numeric guard in summaries and proposals. Session summaries also included private detail. Account notifications on 29 Nov and 1–7 Dec exceeded the session-only rule. Check account privacy before further review. |
| 391.5 | Craig confirmed receipt on 6, 13 and 20 Dec. Each job at 19:00 London recorded one successful send with 8, 16 and 34 findings respectively. | The digest names at most 12 entries and omits the proposed action. It aggregates healthy jobs and omits deployed red CI. It shows backup and offsite proof. The daily drill verifies the weekly proof. Align the remaining specification with Decision 513 and the current restore design. |
| 391.6 | Runtime and independent sample recorded. Stay on Pro. The fix task had three setup errors and one spend-limit rejection. The proposal task had one synthetic success. Neither is a review run. | Shared meters gave one isolated scheduled review window, with no visible weekly movement at whole-percent precision. Full historical per-run percentages are unavailable. Measure before and after natural runs, separating the fix, proposal and interactive use, resets and holiday promotion. |
| 391.7 | Craig confirmed on 22 Dec that he told Mark about AI review of his chats. | Complete. |
| 391.8 | The 9 Dec go is recorded in Decision 529. Batch 393 closed and 392 shipped. | Keep the plan recommendation separate from that authority. No plan change. |

## Independent sample

Checked 24 filed fault claims across dates, surfaces and confidence levels against the original output and applicable stored packet, chat, timestamp or source rule. Counted claims rather than unique causes. The same fault on two dates is two checks. A later fix, queue status or model statement was never sufficient evidence.

| Result | Checks |
|---|---|
| 20 supported | Two first-night baseline discrepancies, one timer mix-up, two overnight ranges, two later baseline discrepancies, two chat contradictions, three internal terms, three blanket range claims, one zone contradiction, two expired windows, one mixed weekly baseline and one premature retrospective claim. |
| Two false positives | The 20 and 21 Dec cooling claims were consistent with the low-temperature alternative in the credit rule and the explicit output instruction. The proposed wording is a separate question. |
| Two unresolved | The 10 Dec wind wording and 21 Dec chat scope each had a plausible alternative reading. |
| Two additional suggestion premises supported | A repeated question and a later recurring display issue were independently evidenced. |

That is 20 of 24 fault claims supported, or 22 of 26 with suggestions. This judgement sample cannot establish recall or a population accuracy rate.

## Before close-out

Keep the private evidence and billing details out of the public repository. Verify privacy and the permitted output boundaries first. Make partial runs visible and reconcile the missing filings. Resolve coverage and digest scope, and obtain clean [allowance measurements](https://claude.ai/settings/usage) without forcing a task. The [monthly API credit](https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans) only offsets eligible usage actually incurred.

92 focused queue, digest and privacy-guard tests passed against disposable Postgres. No implementation changed. The full release gate, CI waves, documentation PR and production promotion were not run because acceptance remains open.

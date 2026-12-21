# Suggestions for Mark · 21 Dec

**Approved 21 Dec, release conditional.** Craig approved the four design choices, exact words, task, one synthetic cloud round, then live credentials and release if the test and gates pass. The screenshots and all local examples use invented data.

## What Mark would do

    Suggest a change · Coach pass-on · Save note
                       ↓
               One private thread
                       ↓
              Review a proposal
                ↙      ↓      ↘
          Change it   Yes    Leave it
              ↓        ↓         ↓
          New draft   Checks    Closed
                       ↓
              Automatic or Craig
                       ↓
              What's changed

Mark gets a specific change he can judge. Only a yes to the current proposal can release it for work. A revision makes the previous proposal ineligible. Leaving it closes it. Neither action changes his plan or undoes the original rating or email.

## Decisions for the local build

1. **Private history.** One migration adds profile-owned rounds to the existing queue, with row security and no browser database access. Record the source event, request key, version, dispatch, private proposal, decision and time. Keep only codes, IDs and dates in the shared queue for these threads. Extend the 90-day closed-item wipe to all private copies. Keep minimal replay protection after closure. Leave existing items, original chat and feedback retention alone.
2. **Private interpretation and cost.** The app uses a separate, short server-side Sonnet call to turn free text into a fixed set of request codes. After claiming the item the Pro task gets only codes, a round ID and the public display settings. The app inserts personal values privately. Unsupported requests go to Craig. A Pro-only alternative uses categories selected in the app and sends more unmatched requests to Craig. No raw queue feed in the new task. A tool response can become part of a saved session.
3. **Approval authority.** Allow only an approved, narrowly specified presentation change or an eligible existing technical fix. Reject arbitrary web code. Check the exact permitted public change against the server's current approval again before merge. The unchanged alternative sends all web and new wording work to Craig.
4. **Intake and visibility.** Open threads automatically for new pass-ons and explicitly saved written corrections as well as the new form. Preserve the pass-on email and its honest success condition. Stop logging both question and summary. Use the app to show progress without a new push. Existing notifications still apply to shipped changes.

## What was verified · 392.1

On 21 Dec both production paths served main at `83adb474`, with the database ready. The web root and login loaded. Both hosts required authentication for chat, daily loop, changes and queue. A direct authorised queue GET succeeded. The new route returned 404. The feedback route refused GET as expected. No production submissions or decisions were made.

- The production database matches the app's project. Migration 047, row security, no client policy and the partial unique index are live. Pass-ons and written corrections exist with owners. The weekly reviewer already uses the suggestion source. The first automatic fix is verified and marked notified.
- The live Claude Pro account lists only the daily review and fix tasks. Railway has the shared ops credential and no suggestion task configuration. Recheck remaining usage and the credit cap before any real run.
- The daily review feed independently includes original chat and rating text. Keep linked suggestion content out of routine logs on that route too. Check packet echoes and restrict the reviewer to metadata for affected entries where necessary. This can reduce what the reviewer can check. The daily reviewer can triage new items. The fix routine can move an eligible technical item through approval itself. Generic ops writes can replace a proposal or change lane. None proves Mark said yes. The current gate checks Python files, rejects new prose and web changes, and refuses weekly suggestions. Its test job runs without secrets. Keep it that way.
- The 14-day feed window bounds events and packets. The queue listing has no equivalent time filter. The current wipe clears only the words field. The shared What's changed page cannot carry private samples.

## Intake and replay · 392.2–3

The new form belongs under More → For you → Suggestions. Before this change a coach pass-on generated a fresh fingerprint on each attempt. Use the original chat turn identity across retries, including acknowledged mistakes and failed email attempts. The email route must still accept the message before the coach claims delivery. The old alert included the question and summary in its error log. Remove these fields before logging and guard exception paths. No historical logs were inspected or changed.

A rating and its reason buttons can resend the same note. Start once for a new written correction, never for a rating or tag alone. Keep an edit on the thread, invalidate a stale proposal and coalesce pending edits. A different saved correction supersedes an open round. An explicit revision creates a new round on the same item. Repeated words with the same owner and source match while open or within five minutes of creation. The original request key stays protected after closure. Do not join unrelated requests by similarity. No historical backfill.

Enforce unique submission and round keys in PostgreSQL. Reserve capacity and commit a single claim before contacting an external service. Use one shared limit of three rounds per London day, including revisions. Queue excess work. Refuse a second start after a timeout or crash until Craig can reconcile the first attempt. Wait for the callback even if the response was lost. Never use a retrying client for a start. A stalled round is the cost of preventing duplicate spend.

[Anthropic's trigger reference](https://platform.claude.com/docs/en/api/claude-code/routines-fire) documents no idempotency key. Each successful POST starts a new session. Only the item UUID goes in the text field. The task credential grants trigger access only. Limits are 30 starts per task per hour shared with manual starts and re-arms, and 100 API starts per account per hour.

## Proposal and routes · 392.4–6

A private Sonnet call interprets the request and drafts the proposed change. The task checks the category against the allowed routes using only codes. The app checks the wording. For a sleep label change it renders the exact before and after on the owner’s most recent scored day. Missing evidence goes to Craig. Other proposals use a private textual example from the request. The app refuses digits, identical examples and known internal terms in those drafts. AI classification and the accuracy of generated examples still need a real test. A yes leaves the training plan untouched.

| Current answer | Destination |
| --- | --- |
| Change it | One new round on the same item. Old callbacks cannot overwrite it. |
| Leave it | Close without a run or a fix. |
| Yes to approved presentation | Only a public-safe wording or layout change from a restricted catalogue in designated files, exactly matching the approval. |
| Yes to a technical correction | Existing lane only if permitted, including a display error or extra caution within existing rules. |
| Yes to coaching or health | Craig, including changes to advice or safety rules. No evidence automation until 394 is live. |
| Yes to protected or uncertain work | Craig with the decision attached. Includes money, accounts, access, deletion, prompts, migrations, hosting, dependencies and loop rules. |

Keep the approval outside mutable ops metadata. Block general approval writes for these threads. Only the owner can decide. Preserve the failing-first test, CI, time and volume limits, two-failure stop, production watch and rollback. A yes cannot make a protected change eligible. The proposal task cannot push, approve or ship. Before any public branch, the fixer may receive only approved public-safe operations and synthetic tests.

## Exact wording for review · 392.7

The following is proposed fixed text. The sample is invented. Each live finding, proposed change and sample will depend on the request.

| Where | Mark sees |
| --- | --- |
| More | Suggestions · Ask for a change and see what happens next |
| Page | Suggestions |
| Introduction | You can suggest a change here. Notes you save with a rating and points the coach passes on to Craig will show here too. |
| Empty | You haven’t suggested any changes yet. |
| New | Suggest a change |
| Question | What would you like to be different? |
| Privacy | Only you can see this in the app. Craig can check it if he needs to. Claude helps put the suggestion together. |
| Submit | Send suggestion |
| Source | You suggested this · You told the coach · You left a note with a rating |
| Loading | Loading suggestions… |
| Waiting | Your suggestion is saved. It may take a few minutes to put together an example. |
| Daily limit | Your suggestion is saved. We’ll pick it up tomorrow. |
| Uncertain start | There’s a delay. You don’t need to send it again. |
| Missing detail | We need more information to show you an example. Craig will check it. |
| Proposal | What we found · What would change · How it looks now · How it could look |
| Sample | This is an example using your information. Your coach may word it differently. |
| Automatic | If you say yes, the app will check the change before it goes live. |
| Craig | If you say yes, Craig will review the change before anything happens. |
| Coaching | This could change your coaching or health advice. Craig needs to check it first. |
| Actions | Yes, do it · Change it · Leave it |
| Revision | What would you like to change? · Send changes · Cancel |
| Revised | Your changes are saved. A new example is on the way. |
| Approved | You said yes. The change is waiting for checks. |
| Handed on | You said yes. The change is waiting for Craig. |
| Held | The change didn’t pass its checks. Craig will take a look. |
| Left | You left this suggestion. Nothing will change. |
| Shipped | This change is live. · See what’s changed |
| Undone | This change has been taken back out. |
| Out of date | There’s a newer version. Read it before you decide. · Show latest |
| Failed read | We couldn’t load your suggestions. · Try again |
| Failed save | We couldn’t confirm that was saved. · Check again |

### Exact example on a phone

The owner’s note, revision, source date, scores and dates vary. The screen orders proposals awaiting a decision first. The other examples use generated private text under the same four headings. Approval covers those templates and the fixed words. It cannot pre-approve future generated sentences. There is no new push when a proposal is ready.

| Heading | First proposal | After a revision |
| --- | --- | --- |
| What we found | The label doesn’t say where the score comes from. | The sleep score label looks like the other labels. |
| What would change | Call it Garmin sleep score. | Show the sleep score label in bold. |
| How it looks now | Sleep score · 73 (19 Dec) | Sleep score · 73 (19 Dec) |
| How it could look | Garmin sleep score · 73 (19 Dec) | **Sleep score** · 73 (19 Dec) |

Only the sleep score label in the comparison table can be renamed or made bold automatically. Other wording and layout go to Craig. A display calculation or visibility of an existing warning can use the existing technical route only if independently reproducible. No coaching, health or symptom changes.

The existing **What's changed** page and push use “What you pointed out about your app is fixed.” or “What you pointed out about your coach chat is fixed.” The page adds “You raised it on {date}.” or “You raised it with the coach on {date}.” These notices are shared with signed-in users. The private thread, before and after, and figures never appear there.

## Scheduled task for approval

- Create **garmin-coach-propose** on Craig’s Claude Pro account with Sonnet 5.5. API trigger only. No clock, manual retries, repository, GitHub event, connector, setup script, package installation, account changes or extra credits. The existing review and fix schedules stay as they are. The stored task instruction is [here](../agent-commands/loop-propose.md).
- Dedicated environment with outbound access limited to the approved HTTPS host. Supply one random bearer as a host-specific network secret in the Authorization header. No shell secret, general feed token, database or Git access. Stop if the account cannot enforce this. The task may claim a sent item and return a proposal once. It cannot list items, see private messages, approve or ship.
- For the live task use only https://api-production-e2bc7.up.railway.app as HOST. In Railway’s API service configure SUGGESTION_TASK_ID, SUGGESTION_TRIGGER_TOKEN and SUGGESTION_CALLBACK_TOKEN separately from the existing API key and ops credentials. Keep SUGGESTIONS_ENABLED off until the approved cutover. No credentials through chat. The new web entry needs the API switched on to load.
- The server checks the queue every 15 seconds when the scheduler and configuration are enabled. A committed reservation precedes either chargeable call. A lost trigger response can still receive a late callback. Unresolved starts go to Craig after 20 minutes without another chargeable call. Revisions count towards the same three starts per London day. Excess rounds wait.
- The [fire endpoint](https://platform.claude.com/docs/en/api/claude-code/routines-fire) gets just the item UUID in text, version 2023-06-01 and beta experimental-cc-routine-2026-04-01. No redirects. One [Pro session](https://code.claude.com/docs/en/routines) per accepted trigger shares the existing allowance. The transcript can include the ID, codes and public display settings.
- The separate private Messages API call sends the request and relevant summary or revision to Sonnet 5 using the existing server key. It has no tools and uses at most 4,500 bytes of combined instructions, message and response schema, with a 1,000 output token limit. At [current standard prices](https://platform.claude.com/docs/en/about-claude/pricing), budgeting 5,000 input tokens gives up to $0.02 per round and $1.86 for 31 days, plus Pro usage. This is an estimate at those rates. There is no automatic check for future tariff changes.

## Approved test and release conditions

1. Use the wording and limited automatic catalogue above. The alternative is to keep those edits with Craig as well.
2. Run one synthetic cloud round, including creating the API-only task and temporary credentials, one Pro start and up to $0.02. Recheck allowance before starting. Use a [Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) with a temporary local client outside the repository. A separate local service will allow just the two authenticated POSTs for the single invented item, with a throwaway key and no request logging. No production traffic or full local app exposed. Cloudflare terminates HTTPS on this temporary test path. Verify refusal of other requests before firing. Stop the tunnel and retire the test key afterwards. A mocked test alone cannot verify delivery or account permissions.
3. Only after that passes, configure the separate live credentials, migration 048, release through a PR and activation at the above limit. Require both CI waves, API and web verification on both hosts, role checks and a read-only production check of the new queue and task configuration. Disable dispatch if unsafe. Do not roll back the table with real rows. No coaching prompt change or regeneration.
4. Keep live acceptance open. Read back only the ID, round, route, state and timestamps of the first genuine suggestion once it exists. Do not submit on Mark’s behalf.

## Local evidence

- Synthetic PostgreSQL, signed-in app, ASGI and simulated external services. All three inputs, five concurrent submissions, one start, ID-only trigger body, retry after lost response, restart, superseded edits, authorisation, separate owners, stale actions, revision, leave, daily limit, retention, private feed checks and all eight routing categories. Both agreed presentation changes are checked against the approved snapshot. Changing the wrong setting, mixing source edits or lacking a receipt fails.
- A 390 × 844 Chromium phone view submitted a suggestion, reviewed the example, asked for a revision and approved the revised proposal. No horizontal overflow. The other entry points and Leave it were exercised in tests. No real email, push, paid call, GitHub workflow or production write.
- Migration applied, reversed and applied again on scratch data. Offline SQL rendered in both directions. Row security checked. No change to live credentials, ruleset, hosted tasks or production schema.
- Local gate passed on a fresh database. 4,425 API, 65 shared and 735 web tests, Ruff checks and formatting, mypy, build and lint (nine existing warnings). Reusing the first test database left two analyses and a unique fixture name behind, causing two failures on a repeat. No tests were relaxed to clear them.

## Cloud evidence · 21 Dec

The first interpretation failed validation before any trigger. Craig approved a fresh synthetic round subject to the same combined cap. The first item stayed with Craig. The corrected round used constrained JSON, started exactly one Pro session with only the UUID, received its authenticated claim and proposal, and matched the expected example, wording and route on the owner’s screen data. No second start was available. Two interpretations totalled 1,234 input and 241 output tokens, about $0.004878 at standard rates. Both tunnels are closed. The final local gate passed with 4,426 API and 800 shared and web tests. First natural acceptance remains outstanding.

## Production · 21 Dec

[PR #485](https://github.com/CraigR973/garmin-coach/pull/485) shipped after both CI runs passed at `06a4c87c`. The deployed web and API commit was `49d928d4`. Both hosts reported a healthy database and refused unauthorised reads of daily loop, coach messages, suggestions, changes and queue. The web app served the decision controls. Migration 048 has row security, no client policies and two uniqueness constraints. The queue read key worked and the task key could read neither queue nor device suggestions. The production worker’s poll count advanced with no items picked. The task was rechecked enabled using separate production credentials. End-to-end production acceptance awaits the first real suggestion.

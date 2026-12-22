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
- Decision 531 is local pending release. After release, check the one daily-review
  row in job_runs for the London date. Inspect expected and actual counts, pending
  triage and skips. Before release, no receipt is expected. Degraded means at least
  one check failed. Missing means no accepted report, including a possible permission
  block. Never manufacture a receipt to fill a gap.
- On Sunday check the digest job's sent and parts counts against the actual emails.
  Verify the numbered parts, safe action labels, jobs, nightly backup, daily proof
  check and age of the weekly restore proof. The deployed red CI check remains open.
  An accepted send cannot prove receipt.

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

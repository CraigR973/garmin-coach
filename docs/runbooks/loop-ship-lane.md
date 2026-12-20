# The loop's ship lane (Batch 393, Decision #529)

Safe fixes reach production without Craig, behind brakes, and Mark is told of each. No
Claude run can merge: a run only pushes a branch, and a GitHub Actions workflow that
runs `main`'s own copy decides.

```
Fix routine, 12:00 London (Craig's other Claude account, Pro plan)
  takes one fix_alone item, moves it to building
  pushes claude/loop-<item>: one commit, a failing test and the fix
        │
CI runs on that push
        │
loop-ship.yml (main's copy; every job checks its tools out from main)
  gate    no secrets: CI green, a proper loop commit, inside the lane,
          the new test fails on main            ── refused → item back, or to Craig
  ship    item ready, 11:30–20:00 London, under 3 a week, branch holds main,
          production up → pull request → squash-merge → deploy seen
          → item shipped → Mark told            ── a brake → item back, no failure
  watch   production checks finish clear → verified
          a new problem, seen twice → revert → item undone → Craig emailed,
          Mark told if he had heard of the fix
```

The workflow polls until six hours after the merge or 345 minutes of polling, whichever
comes first. For Batch 393's first live proof, read-only watchdog and serving-commit checks
overlapped the workflow and continued through six hours after deployment.

An item that goes back for another try loses its branch: the retry pushes the same name
and may never force-push, so a branch left behind would refuse it. An item sent to Craig
keeps its branch to look at. The routine hands back an item it cannot finish (a refused
push, or one an earlier run left in `building` with no branch pushed), a failure counted,
so no item waits in `building` for a fix that is not coming (13 Dec).

The routine's instructions: `docs/agent-commands/loop-fix.md`. The lane's rules:
`apps/api/src/tools/loop_ship.py`. Mark's notices: `apps/api/src/services/whats_changed.py`.

## Craig's steps

Never paste a token into a chat, a commit or a PR.

**A. Protect `main`.** On GitHub: the repository → **Settings → Rules → Rulesets → New
ruleset → Import a ruleset**, and choose `docs/runbooks/main-ruleset.json` (download it
from the repository first). If GitHub refuses the file, make it by hand: **New branch
ruleset**, name `main: pull requests only`, enforcement **Active**, bypass list **empty**,
target **Include default branch**, and tick:

- **Restrict deletions**;
- **Require a pull request before merging**, required approvals **0**, allowed merge
  methods **Squash** only;
- **Block force pushes**.

Leave **Require status checks to pass** off: the workflow's own revert starts no CI, so a
required check would block the very merge that undoes a bad fix. The gate checks CI on the
loop's branch, and the merge takes only that exact commit.

From then on nobody can push to `main` directly, Craig included: every change lands
through a pull request, the agents' close-out docs too (`closeout.md` says how).

**B. Let the workflow open pull requests.** **Settings → Actions → General → Workflow
permissions:** tick **Allow GitHub Actions to create and approve pull requests**, and save.
Leave the default permission at read: the workflow asks for write only in the jobs that
merge.

**C. Give the workflow the feed token.** **Settings → Secrets and variables → Actions →
New repository secret:** name `OPS_FEED_WRITE_TOKEN`, value the same as the Railway `api`
service's `OPS_FEED_WRITE_TOKEN`.

**D. Make the fix routine**, on the Claude account that runs the daily reviewer. At
claude.ai, under **Code**, open **Scheduled tasks** and create a new one:

1. **Repository:** `CraigR973/garmin-coach`, on `main`.
2. **Environment:** a new one named `garmin-coach-fix`:
   - **Network access:** **Limited**, with **Allow package managers** ticked.
   - **Allowed domains:** `api-production-e2bc7.up.railway.app`
   - **Network secrets → Add:** type Bearer, allowed website
     `api-production-e2bc7.up.railway.app`, header `Authorization`, prefix `Bearer`,
     value the feed token (the reviewer's).
   - **Setup script:**

     ```bash
     set -e
     cd /home/user/garmin-coach/apps/api
     command -v python >/dev/null || ln -s "$(command -v python3)" /usr/local/bin/python
     python -c 'import sys; assert sys.version_info >= (3, 12), sys.version'
     grep -E '^[A-Za-z0-9_.-]+==' requirements.lock | sed -E 's/[[:space:]]*\\$//' > /tmp/lock.txt
     PIP_BREAK_SYSTEM_PACKAGES=1 python -m pip install --use-pep517 --ignore-installed -r requirements-dev.txt -c /tmp/lock.txt > /tmp/pip.log 2>&1 || { tail -n 15 /tmp/pip.log; exit 1; }
     python -c 'import fastapi, pytest, mypy, ruff'
     ```

     Each line answers a failed run (14–15 Dec); this script first passed on 15 Dec, in
     43 seconds. The script runs as root from a temporary folder, not from the repository,
     which is cloned to `/home/user/garmin-coach`. The image's `python3` is Ubuntu 24.04's
     own Python 3.12: pip refuses to install into it without `PIP_BREAK_SYSTEM_PACKAGES`,
     and Ubuntu's own setuptools cannot build `http-ece`, the lock's one package with no
     wheel, so `--use-pep517` builds it with a fresh setuptools. The lock pins a newer
     setuptools, and pip cannot remove Ubuntu's, so `--ignore-installed`. The routine runs
     `python -m …`, so `python` must exist. A run's log cuts a long error short, so pip
     writes to a file and only its last lines are printed. A setup that passed is reused
     for about two days; a failed setup ends the run in seconds, before any model turn,
     and the app sees no request.
   - Leave **unrestricted branch pushes** off, so a run can push only `claude/` branches.
3. **Connectors:** remove any that are listed.
4. **Prompt:** `Follow docs/agent-commands/loop-fix.md exactly. Push only your claude/loop- branch; never merge.`
5. **Model:** **Sonnet 5.5**.
6. **Schedule:** custom, `CRON_TZ=Europe/London 0 12 * * *`.
7. Save it, then **switch it off** until step F.

**E. The drills.** Tell the session running 393 when A to D are done. It then runs, each
with your go:

1. **The ruleset holds:** an empty commit pushed straight to `main` is refused.
2. **The revert path works:** a one-line docs commit merged by pull request, then
   **Actions → Loop ship lane → Run workflow** with that commit. The workflow opens and
   merges its own revert, production serves it, and you get the email "A loop fix was
   undone". It refuses anything but a docs-only commit on `main`, and moves no queue item,
   so Mark hears nothing.
3. **The gate holds** (after F): a `claude/loop-drill` branch whose commit is not a loop
   pull request. The gate refuses it and you get "The loop pushed a fix its ship lane
   could not read".

**F. Switch on.** **Settings → Secrets and variables → Actions → Variables → New
repository variable:** `LOOP_SHIP_ENABLED` = `true`. After drill 3, switch the fix routine
on. Then tell Mark in your own words, for example: "The app can now fix some of its own
faults. Each one shows under More → What's changed, and your phone tells you."

## Pausing it

- **Stop new fixes:** switch the fix routine off. Nothing in the app depends on it.
- **Stop the workflow too:** set `LOOP_SHIP_ENABLED` to `false`; a branch already pushed
  is then ignored. A watch already running finishes; cancel it in **Actions** to stop it.
- An item left in `building` by a pause: if its branch was never pushed, the next run
  hands it back by itself. If it was pushed, move the item to `proposed` and delete its
  `claude/loop-` branch, or the retry's push is refused and counts as a failure.
- To send an item Craig was given back to the loop, delete its `claude/loop-` branch
  first, for the same reason.

## Reading a run

- A Claude Code session on the account that owns the routines can list, read and start
  them with its `RemoteTrigger` tool: `list_runs`, then `get_run_log`; `run` starts one
  at once. The fix routine is `trig_014FZ6o9aVaLcHJmq76h9K8N`, the reviewer
  `trig_01KLRAUhRyY8Kq7Dy36XHR3j`. Anywhere else: claude.ai → **Code → Scheduled tasks**
  → the routine → its runs.
- The schedule fires a few minutes late (12:02 to 12:09 seen).
- A run started outside 11:30–20:00 London still proves everything but the merge: the
  lane holds its fix (no failure counted, the branch deleted) and the next run redoes it.
- Until a fix merges, do not merge anything else to `main`: a branch behind `main` is
  held (`behind_main`). During a watch, leave `main` alone too, so that a redeploy cannot
  look like the fix's fault.

## What reaches Craig

Emails, through the app's alert relay:

| Subject | Means |
|---|---|
| The loop pushed a fix its ship lane could not read | A `claude/loop-` commit with no readable item; nothing merged |
| The loop's ship lane broke before a merge | A step failed before the merge; nothing merged |
| A loop fix merged but production never served it | Merged, but the deploy did not show within 15 minutes |
| A loop fix was undone: production reported a new problem | The watch reverted it |
| A loop fix needs undoing and the revert failed | Undo it by hand now |
| Another change landed while a loop fix was under watch | The watch stopped: it cannot tell whose change made a problem |
| The watch on a loop fix broke | The six-hour watch did not finish |

The Sunday digest lists every shipped change ("CHANGES SHIPPED") with its item, pull
request and any revert.

## What the ruleset does not stop

A run acts on GitHub with the access Craig's Claude account gives it. Anthropic's proxy
refuses the API calls that open pull requests, and the routine's instructions forbid it,
but a run that found another way to open and merge a pull request through GitHub's API
would not be stopped by the ruleset (a merge through a pull request is allowed). The
routine reads only the app's own queue (Mark's points and the reviewer's findings), and
treats it as data, so the way in is narrow; it is stated here so it is never forgotten.

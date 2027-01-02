# Command: closeout

Close out a completed batch. **Automatic on this project since 2026-09-03** —
run it yourself once the implementation is done and the gate is green, rather
than waiting to be asked. See "Batch close-out is automatic" in `AGENTS.md` for
the gate this depends on and the short list of steps that stay explicit.

## Inputs

- Batch id, for example `1` or `Batch 1`.

## Procedure

1. Read `STATUS.md`, `AGENTS.md`, `ARCHITECTURE.md`, `DECISIONS.md`,
   `docs/phase-batches.md`, and `docs/runbooks/deploys-ongoing.md`.
2. Confirm the batch's implementation is complete and its gate is green
   (see `AGENTS.md`). Explicit user request is no longer required on this
   project, but a red or unrun gate still stops the close-out.
3. Confirm the batch row is not already struck through and not marked `Shipped`.
4. Confirm the branch contains only the intended batch work.
5. Commit any reviewed implementation changes using Conventional Commits.
6. Push the branch and poll GitHub CI until it is green.
7. Confirm any required preview review is complete. Vercel previews are staging;
   Railway is main-only unless a separate backend environment is added later.
8. Merge to `main` using the repo's normal GitHub path or an equivalent
   non-interactive merge that preserves reviewed commits.
9. Wait for production deploys:
   - Railway backend auto-deploys from `main`.
   - Vercel frontend auto-deploys from `main`.
10. Verify production, not only HTTP 200:
    - `/api/v1/health` is healthy and reflects the expected deployed commit when
      the endpoint exposes a commit SHA.
    - The production web URL loads.
    - A non-mutating smoke check for the closed batch passes.
    - The exact routes, on both Railway direct
      (`https://api-production-e2bc7.up.railway.app`) and the Vercel proxy
      (`https://garmin-coach-one.vercel.app`): `GET /api/v1/health` shows the
      merged SHA, `GET /api/v1/health/ready` shows `db: ok`, and
      unauthenticated `GET /api/v1/daily-loop` and `GET /api/v1/coach/messages`
      return 401. Web `/` and `/login` return 200 on the Vercel URL.
      `garmin-coach.vercel.app` is a different, parked project.
    - **If this batch bumped a prompt version, check what that orphaned.** A
      stored analysis is served only while its `prompt_version` matches the
      current constant, so a bump silently makes every earlier generation
      unreachable — including one an *earlier batch* deliberately regenerated.
      List the affected `analysis_type`s, drive the real lookup (not a version
      string comparison) to see what the endpoint now returns, and regenerate
      anything a user would otherwise find blank. For Trends, use the
      profile-scoped report for each bucket: `bump_withdrew_current_surface`
      means an older narrative exists for the page's current subject date;
      `current_period_is_unwritten` means a normal new-period gap, not a
      prompt-withdrawal finding. Batch 227 bumped
      `trends-month-v5` → `v6` nine hours after Batch 225.5 regenerated that
      narrative to correct a false VO2 max story, and left Mark's Trends page
      empty on the surface his original complaint came from.
11. Update durable docs on `main`:
    - `STATUS.md`: current state, next step, gotchas, dated log entry.
    - `DECISIONS.md`: append only if the batch made or changed a durable
      decision.
    - `ARCHITECTURE.md`: tick or revise roadmap/spec items touched by the batch.
    - `docs/phase-batches.md`: strike through the batch title and set status to
      `Shipped`.
12. Commit the closeout docs with a Conventional Commit message, on a branch
    `chore/closeout-<batch>` cut from `origin/main`.
13. Land them through a pull request: push the branch, open a pull request to
    `main`, and squash-merge it (`gh pr merge <number> --squash`). Since Batch 393
    (`docs/runbooks/loop-ship-lane.md`, step A) `main` refuses a direct push, from
    anyone; the ruleset requires no checks, so a docs-only pull request may merge
    without waiting for its CI, as the direct push did.
14. Wait for the docs-only production redeploy if auto-deploy starts another run,
    then re-check `/api/v1/health` and the web URL.
15. Report the closed batch, commits, CI result, deploy verification, and next
    unshipped batch.

## Guardrails

- Do not close out a batch with failing CI, unreviewed preview changes, or
  uncommitted work.
- Do not silently reverse decisions; append a new decision if course changes.
- A prompt-version bump is a user-visible change, not bookkeeping: it withdraws
  every stored analysis at the old version. Never bump one without deciding, in
  writing, what gets regenerated.
- Never release a change to the morning prompt between the day's brief and 11:15
  London. A stored morning on another prompt version does not stand
  (`_stored_morning_stands` in `services/morning_analysis.py`), so the 11:00 job
  writes that day's brief again, and Mark finds other words in one he has read.
  Batch 425 merged at 09:54 and did this.
- Never use shell `cd`; use absolute paths and `git -C`.

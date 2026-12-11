# Batch 393 — What's changed: the words

**Signed off by Craig on 11 Dec 2026** ("Signed off", Decision #529), with section 7's AGENTS.md text. From Batch 393, Mark is told of every fix the app makes to itself:
on a new page, and by a push. Every sentence below is fixed text in the app, put together
from the fixed parts of a fix (what kind of fault, where it showed, who found it, and
dates), never written by a model, so nothing reaches him that you have not read here.
Nothing here changes a prompt. Every date is invented.

## 1. The page

**Where:** More → For you → **What's changed**, under Holiday. A push about a change opens
it.

| Part | Words |
|---|---|
| Menu line | What's changed |
| Menu description | What the app has fixed |
| Page title | What's changed |
| Under the title | Every fix the app makes to itself, newest first. |
| Nothing yet | Nothing yet. When the app fixes something, it will show here. |
| While loading | Loading the changes… |
| If it cannot load | Changes unavailable, the app's usual error line, and Try again |

**Each entry** is the day it went live, what changed, and who found it; a fix taken back
out has one more line, in the warning colour. For example:

> **9 Dec**
> A figure in your morning brief now matches your watch data.
> The app's daily check spotted it on 7 Dec.

> **8 Dec**
> A fault behind the scenes with your sessions coming in from Garmin is fixed.
> The app's own monitoring spotted it on 6 Dec.
> Taken back out on 8 Dec: it caused a problem, so things are back as they were.

## 2. What changed: one sentence per entry

**A fault he would see himself**, by the kind the daily check files:

| Kind of fault | Sentence |
|---|---|
| A wrong figure | A figure in your {place} now matches your watch data. |
| Two places disagree | Your {place} now gives the same figure as the rest of the app. |
| A question left unanswered | The coach chat now answers the question you asked. |
| The app's own jargon | Your {place} no longer uses the app's own jargon. |
| A safety floor missed | Your {place} is now more careful. |
| A symptom not acted on | Your {place} is now more careful when you say you feel unwell. |

**{place}** is where it showed: morning brief, ride read, strength session read, walk read,
stretching read, weekly review, monthly review, coach chat, or app.

**A point he raised himself** that is none of those kinds:

> What you pointed out about your {place} is fixed.

**A change the app's weekly check suggested** (from Batch 392, after his yes):

> The change the app suggested for your {place} is done.

**A fault behind the scenes:**

> A fault behind the scenes with {what it does for him} is fixed.

**{what it does for him}** names the background job in his terms: your morning data coming
in; your sessions coming in from Garmin; your session reads; your bedroom temperature
readings; the bedroom fan; spotting when you wake up; your evening reminders; your rides
reaching Zwift; your weekly review; your long-term trends; your usual ranges; your reads
being written; the checks on your reads; and for anything else, the app's work in the
background.

## 3. Who found it

| Found by | Sentence |
|---|---|
| His correction or dispute | You raised it on 7 Dec. |
| A point he passed on through the coach | You raised it with the coach on 7 Dec. |
| The weekly check's suggestion | The app's weekly check suggested it on 7 Dec. |
| The daily check (the reviewer) | The app's daily check spotted it on 7 Dec. |
| The app's alerts and job checks | The app's own monitoring spotted it on 7 Dec. |
| Anything else | Spotted on 7 Dec. |

## 4. Taken back out

> Taken back out on 9 Dec: it caused a problem, so things are back as they were.

## 5. The pushes

Title **What's changed** on each; tapping opens the page. His quiet hours and his
switch for all notifications apply; there is no separate switch for these.

- **A fix he would see, one he raised, or one the weekly check suggested:** at once,
  when it goes live (between 11:30 and 20:00 London). The body is the entry's sentence,
  for example:
  > A figure in your morning brief now matches your watch data.
- **Sundays at 19:00, with your digest,** one push for the week's fixes he has not yet
  been told of (behind-the-scenes fixes, and any whose push quiet hours held back):
  > This week the app fixed two faults. Tap to see what.

  The count is a word up to nine ("one fault", "two faults"). If that push is held too,
  the fixes stay on the page; no later push repeats them.
- **A fix taken back out,** only if he was told of it:
  > A recent fix caused a problem, so it has been taken back out. Tap to see.

## 6. Never shown to him

A fix that was refused, held by a brake, handed to you, or not yet live; the revert drill;
anything without a fix behind it.

## 7. The AGENTS.md amendment (393.4)

New section, after "Batch close-out is automatic". It is on the branch as written here.

> **The loop's lanes (Batch 393, Decisions #507, #529)**
>
> The self-improving loop (G14) files what it finds in the app's queue
> (`improvement_items`), and each item has a lane:
>
> - **Fix alone**: a technical fault, a wrong figure, or more caution. The fix routine
>   (`docs/agent-commands/loop-fix.md`) writes a failing test and the fix and pushes a
>   `claude/loop-` branch; the ship lane (`.github/workflows/loop-ship.yml`, runbook
>   `docs/runbooks/loop-ship-lane.md`) merges it behind its brakes, without Craig. That
>   merge is the lane's close-out. No session merges a `claude/loop-` branch by hand, and
>   none changes the lane's rules (`apps/api/src/tools/loop_ship.py`), its workflow or its
>   deny list without Craig's go.
> - **Mark's yes**: wording, layout and what he sees. Once Batch 392 is live, Mark's yes
>   counts as Craig's sign-off for wording Mark asked for himself; until then, as before.
> - **Evidence**: a coaching or health change. Until Batch 394 is live, these stay with
>   Craig.
> - **Craig**: money, his accounts, deleting data, loosening a symptom rule, and anything
>   the lane refuses or hands on.
>
> Whatever the lane, these still come to Craig: Mark-facing words Mark did not ask for;
> destructive or irreversible operations; credential and hosting changes; spending real
> Anthropic money beyond a close-out's own needs; a change to a prompt or its version;
> migrations; dependency, workflow and hosting files; the coaching and symptom floors; and
> the loop's own rules.
>
> Mark is told of every fix that ships (`services/whats_changed.py`). A fix made by hand
> for a queue item is moved to `shipped` through the ops feed, so he hears of it too.
>
> Since the ship lane's ruleset, nobody pushes to `main` directly: every change lands
> through a pull request, close-out docs included (`closeout.md`, step 13).

# The loop's private feed (Batch 390, Decision #512)

The daily reviewer (Batch 391) reads Mark's recent conversations, reads, ratings and
check-ins, and files findings, through the private API. The read and write gates can be
configured separately. Decision 513 uses the same value for both because Claude
injects one secret for this host. There is no role separation between those gates
in production. The proposal task has a different credential.

Decision 531 shipped on 22 Dec in PR #487. Keep the instructions and API together
when deploying or reverting. The old free-text filing contract returns 422.

| Route | Token | Returns |
|---|---|---|
| `GET /api/v1/ops/review-feed?period=daily&cursor=&limit=300` | read | Chat turns, reads, ratings, check-ins, unhealthy jobs and queue items, oldest first, at most 300 a page, with a cursor |
| `GET /api/v1/ops/packets/{analysis_id}` | read | The stored packet a read was written from (inside the window) |
| `GET /api/v1/ops/items?state=open\|all` | read | Queue items, newest first |
| `POST /api/v1/ops/items` | write | Review or suggestion with fixed codes, a real recent event reference, a slot and private words |
| `PATCH /api/v1/ops/items/{id}` | write | Reviewer moves a new item to triaged with a lane, action and confidence. Separate workflows own later transitions |
| `POST /api/v1/ops/review-report` | write | Once per London date from 21:30 to midnight. A duplicate or early report returns 409 |

Use the [reviewer's contract](../agent-commands/loop-review.md) for request examples.
The feed accepts `period=daily` (26 hours) or `period=weekly` (seven days), ending
just before 21:30 London. Keep the period on each page. For a separate investigation
omit period and optionally give `since` in UTC. The feed and packet window is 14 days.
The queue listing has a separate 300-item cap and can include older items.

Every call sends `Authorization: Bearer <token>`. A missing or incorrect token
returns 401. An unset gate returns 404. See the [task runbook](daily-review-task.md)
for configuration. Never paste a token into a chat, a commit or a PR.

## What the queue keeps

`improvement_items` holds one row per finding. Repeats with the same fingerprint fold
into the open row (`occurrences`). For new review filings the API builds the summary, detail and
fingerprint. Only `words.loop` accepts prose. Legacy rows can still contain private
text elsewhere. Never forward summaries or proposals. The daily
`improvement-items-retention` job (03:55 UTC) wipes the words field 90 days after a row closes
(Craig's choice). States move by `services/improvement_items.TRANSITIONS`; a closed
row (`verified`, `undone`, `dismissed`) never reopens, and the next occurrence opens a
new row.

## A suggestion handed to Craig (Batch 410, Decision #536)

When the suggestion task cannot show Mark an example (a coaching or health change, or a
draft it cannot word plainly), the item sits `escalated` in Craig's lane with its round
`needs_review` and no `ownerApproval`. The write token above is refused on it, and on
every item of Mark's he has not approved: his requests are never the agent's to decide.
Craig answers it himself, from a checkout of `main`:

```bash
PYTHONPATH=apps/api railway run --service api apps/api/.venv/bin/python -m src.tools.answer_suggestion --item a1b2c3d4 --shipped --batch 400 --pr 450
```

or, to leave it with one line Mark reads as "Craig's answer:":

```bash
PYTHONPATH=apps/api railway run --service api apps/api/.venv/bin/python -m src.tools.answer_suggestion --item a1b2c3d4 --left --reason "One line for Mark."
```

Each is a dry run that prints the states before and after; add `--commit` to write. A
shipped answer puts the item on What's changed and tells Mark as any shipped change does;
a left one dismisses it. The audit row (`suggestion_answered`) keeps the outcome, the batch
and pull request, and the states before, so an answer can be undone by hand.

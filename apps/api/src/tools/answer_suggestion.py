"""Answer a suggestion the app handed to Craig (Batch 410).

When the suggestion task cannot show Mark an example of a change (a coaching or health one,
say), ``suggestion_dispatch.hand_over`` hands his suggestion to Craig: the round is
``needs_review``, the queue item ``escalated`` in Craig's lane, and Mark has approved
nothing. The queue then refuses every move for it (``improvement_items.update_item``:
"Owner decision required"), and that guard stays: the ops feed's write token is the loop
agent's, and Mark's requests are never the agent's to decide. This command is Craig's
answer instead, run by him:

- ``--shipped --batch N --pr N``: the change is live. The item moves to ``shipped``, so it
  is on What's changed and Mark is told as for any shipped change; his thread shows
  "This change is live."
- ``--left --reason "..."``: Craig leaves it, with one line for Mark. The item is
  dismissed; his thread shows "Craig's answer:" above the reason.

Run it from a checkout of ``main`` with production's settings::

    PYTHONPATH=apps/api railway run --service api apps/api/.venv/bin/python \\
        -m src.tools.answer_suggestion --item a1b2c3d4 --shipped --batch 400 --pr 450

``--item`` takes an item's id or its first eight characters, and may be given more than
once. A dry run by default: it prints what each item would become and writes nothing.
``--commit`` writes every answer in one transaction, and refuses all of them if any item
is not a suggestion handed to Craig. Each answer leaves an audit row
(``suggestion_answered``) naming the outcome, the batch and pull request, and the states
before, so it can be undone; neither Mark's note nor Craig's reason is copied into it (the
round keeps the reason, and the 90-day words wipe clears it with the rest).
"""

from __future__ import annotations

import argparse
import asyncio
import faulthandler
import json
import re
import sys
import uuid
from datetime import UTC, datetime
from typing import Any, Final
from zoneinfo import ZoneInfo

import structlog
from fastapi import HTTPException
from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Analysis
from src.models.operations import ImprovementItem
from src.services import whats_changed
from src.services.suggestions import answer_for_craig, current, handed_over

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

AUDIT_TYPE: Final = "suggestion_answered"
AUDIT_PROMPT_VERSION: Final = "suggestion-answered:v1"
#: Craig's reason is one line Mark reads on his phone.
REASON_MAX_CHARS: Final = 280
LONDON: Final = ZoneInfo("Europe/London")
_BATCH: Final = re.compile(r"[1-9]\d{0,3}(?:\.\d{1,2})?")
_ITEM: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){0,3}(?:-[0-9a-f]{12})?")
#: A stuck run must not hold its rows locked on production (the watchdog exits it).
WATCHDOG_SECONDS: Final = 120


def checked_reason(parser: argparse.ArgumentParser, reason: str | None) -> str:
    if reason is None or not reason.strip():
        parser.error("--left needs --reason: one line for Mark")
    if "\n" in reason or "\r" in reason:
        parser.error("the reason is one line")
    text = " ".join(reason.split())
    if len(text) > REASON_MAX_CHARS:
        parser.error(f"the reason is over {REASON_MAX_CHARS} characters")
    return text


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m src.tools.answer_suggestion")
    parser.add_argument(
        "--item",
        action="append",
        required=True,
        help="the queue item's id or its first eight characters; repeat for more",
    )
    outcome = parser.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--shipped", action="store_true", help="the change is live")
    outcome.add_argument("--left", action="store_true", help="Craig leaves it, with a reason")
    parser.add_argument("--batch", help="the batch that made the change, such as 408")
    parser.add_argument("--pr", type=int, help="the pull request that made the change")
    parser.add_argument("--reason", help="one line for Mark, shown as Craig's answer")
    parser.add_argument("--commit", action="store_true", help="write; without it, a dry run")
    args = parser.parse_args(argv)
    for value in args.item:
        if not _ITEM.fullmatch(value.lower()):
            parser.error(f"--item {value!r}: an id or its first eight characters")
    if args.shipped:
        if args.reason is not None:
            parser.error("a shipped answer takes no reason: Mark sees the change is live")
        if not args.batch or not _BATCH.fullmatch(args.batch):
            parser.error("--shipped needs --batch: the batch number, such as 408")
        if args.pr is None or args.pr < 1:
            parser.error("--shipped needs --pr: the pull request number")
    else:
        if args.batch is not None or args.pr is not None:
            parser.error("a left answer names no batch or pull request")
        args.reason = checked_reason(parser, args.reason)
    return args


async def find_items(session: AsyncSession, given: list[str]) -> list[uuid.UUID] | str:
    """Each named suggestion's id, or why they cannot all be found."""

    found: list[uuid.UUID] = []
    for value in given:
        rows = (
            await session.scalars(
                select(ImprovementItem.id).where(
                    cast(ImprovementItem.id, String).startswith(value.lower()),
                    ImprovementItem.fingerprint.startswith("point:"),
                )
            )
        ).all()
        if len(rows) != 1:
            return f"{value}: {len(rows)} suggestions match"
        found.append(rows[0])
    if len(set(found)) != len(found):
        return "the same suggestion is named twice"
    return found


def _states(item: ImprovementItem, status: str) -> dict[str, str | None]:
    return {"itemState": item.state, "itemLane": item.lane, "roundStatus": status}


async def run(
    session: AsyncSession, argv: list[str], *, now: datetime | None = None
) -> tuple[int, dict[str, Any]]:
    args = parse(argv)
    outcome = "shipped" if args.shipped else "left"
    stamp = now or datetime.now(UTC).replace(tzinfo=None)
    ids = await find_items(session, args.item)
    if isinstance(ids, str):
        await session.rollback()
        return 2, {"refused": ids}
    planned: list[dict[str, Any]] = []
    for item_id in ids:
        try:
            item, row = await current(session, item_id)
        except HTTPException:
            await session.rollback()
            return 2, {"refused": f"{str(item_id)[:8]}: no round to answer"}
        if not handed_over(item, row):
            approved = ", approved by Mark" if item.source_refs.get("ownerApproval") else ""
            refused = (
                f"{str(item_id)[:8]}: not a suggestion handed to Craig "
                f"(item {item.state} in lane {item.lane}, round {row.status}{approved})"
            )
            await session.rollback()
            return 2, {"refused": refused}
        before = _states(item, row.status)
        answer_for_craig(
            item,
            row,
            outcome=outcome,
            stamp=stamp,
            batch=args.batch,
            pr=args.pr,
            reason=args.reason,
        )
        session.add(
            Analysis(
                user_id=item.user_id,
                activity_id=None,
                analysis_type=AUDIT_TYPE,
                subject_date=stamp.replace(tzinfo=UTC).astimezone(LONDON).date(),
                generated_at_utc=stamp,
                prompt_version=AUDIT_PROMPT_VERSION,
                verdict=None,
                context_packet={
                    "itemId": str(item.id),
                    "roundId": str(row.id),
                    "version": row.version,
                    "outcome": outcome,
                    "batch": args.batch,
                    "pr": args.pr,
                    "answeredBy": "operator",
                    "reasonGiven": args.reason is not None,
                    "before": before,
                },
                output_markdown="",
                raw_response={},
            )
        )
        planned.append(
            {
                "itemId": str(item.id),
                "version": row.version,
                "outcome": outcome,
                "before": before,
                "after": _states(item, row.status),
            }
        )
    if not args.commit:
        await session.rollback()
        return 0, {"committed": False, "outcome": outcome, "items": planned}
    await session.commit()
    told: dict[str, int | str] = {}
    if outcome == "shipped":
        # As the ops feed's move does (Batch 393): Mark hears of every change that ships.
        # A push that fails never undoes the answer; Sunday's push still carries it.
        for item_id in ids:
            shipped = await session.get(ImprovementItem, item_id)
            if shipped is None:
                continue
            try:
                told[str(item_id)] = await whats_changed.on_moved(session, shipped, "shipped")
                await session.commit()
            except Exception:
                await session.rollback()
                told[str(item_id)] = "failed"
                log.warning("whats changed notice failed", item_id=str(item_id), exc_info=True)
    return 0, {"committed": True, "outcome": outcome, "items": planned, "told": told}


async def _main(argv: list[str]) -> int:
    from src.database import AsyncSessionLocal

    faulthandler.dump_traceback_later(WATCHDOG_SECONDS, exit=True)
    async with AsyncSessionLocal() as session:
        code, result = await run(session, argv)
    print(json.dumps(result, indent=2, default=str, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))

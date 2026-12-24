"""Versioned owner decisions. Nothing private belongs in the ops proposal."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.operations import ImprovementItem as Item
from src.models.operations import SuggestionRound as Round
from src.services import improvement_items as queue

PENDING = {"queued", "deferred", "interpreting", "sent", "claimed", "delayed"}
AUTO = {"sleep_label", "sleep_emphasis", "figure", "caution"}
#: Batch 410: a round Craig answered with the operator command (``tools/answer_suggestion``).
ANSWERED = "answered"
OUTCOMES = ("shipped", "left")


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def conflict() -> HTTPException:
    return HTTPException(409, "Check the latest suggestion.")


async def serialise(db: AsyncSession, owner: uuid.UUID) -> None:
    # Serialise intake including the first INSERT. No external I/O inside this lock.
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": owner.int >> 66})


async def current(
    db: AsyncSession, item_id: uuid.UUID, owner: uuid.UUID | None = None
) -> tuple[Item, Round]:
    statement = select(Item).where(Item.id == item_id, Item.fingerprint.startswith("point:"))
    if owner is not None:
        statement = statement.where(Item.user_id == owner)
    item = await db.scalar(statement.with_for_update().execution_options(populate_existing=True))
    if item is None:
        raise HTTPException(404)
    row = await db.scalar(
        select(Round)
        .where(Round.item_id == item.id, Round.user_id == item.user_id)
        .order_by(Round.version.desc())
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise HTTPException(404)
    return item, row


async def intake(
    db: AsyncSession,
    owner: uuid.UUID,
    source: str,
    request_id: uuid.UUID,
    note: str,
    *,
    ref: uuid.UUID | None = None,
    summary: str | None = None,
) -> uuid.UUID:
    await serialise(db, owner)
    note = note.strip()
    if not note or source not in {"suggestion", "correction", "pass_on"}:
        raise HTTPException(422)
    replay = await db.scalar(
        select(Round).where(Round.user_id == owner, Round.request_id == request_id)
    )
    if replay:
        if replay.private and replay.private.get("note") != note:
            raise conflict()
        return replay.item_id
    stamp = now()
    # The note is never used as a fingerprint or emitted in SQL diagnostics.
    candidates = (
        select(Round)
        .join(Item)
        .where(
            Round.user_id == owner,
            Item.source == source,
            Round.private.is_not(None),
        )
        .order_by(Round.created_utc.desc())
    )
    if source == "correction":
        candidates = candidates.where(Item.source_refs["analysisId"].astext == str(ref))
        # A replay of an older edit must not supersede a newer proposal.
        already = await db.scalar(candidates.where(Round.private["note"].astext == note).limit(1))
        if already:
            return already.item_id
    else:
        candidates = candidates.where(
            Round.version == 1,
            (Item.closed_utc.is_(None)) | (Round.created_utc >= stamp - timedelta(minutes=5)),
        )
    for first in await db.scalars(candidates):
        if (first.private or {}).get("note") == note:
            if source == "pass_on":
                thread, _ = await current(db, first.item_id, owner)
                previous = thread.source_refs.get("repeatTurns", [])
                thread.source_refs = {
                    **thread.source_refs,
                    "repeatTurns": [*previous, str(request_id), str(ref)],
                }
            return first.item_id
        if source == "correction":
            item, last = await current(db, first.item_id, owner)
            if last.status in PENDING | {"ready"}:
                if (last.private or {}).get("note") == note:
                    return item.id
                last.status = "superseded"
                last.answered_utc = stamp
                db.add(
                    Round(
                        item_id=item.id,
                        user_id=owner,
                        request_id=request_id,
                        version=last.version + 1,
                        status="queued",
                        private={"note": note},
                        created_utc=stamp,
                    )
                )
                item.state = "proposed"
                return item.id
            break
    refs = {"analysisId": str(ref)} if source == "correction" else {}
    if source == "pass_on":
        refs = {"messageId": str(request_id), "answerId": str(ref)}
    item_id = await queue.record(
        db,
        source=source,
        kind="owner_request",
        user_id=owner,
        fingerprint=f"point:{uuid.uuid4()}",
        summary="A change requested in the app",
        source_refs=refs,
        now=stamp,
    )
    created = await db.get(Item, item_id)
    assert created is not None
    created.state = "triaged"
    created.lane = "mark"
    db.add(
        Round(
            item_id=item_id,
            user_id=owner,
            request_id=request_id,
            version=1,
            status="queued",
            private={"note": note, "summary": summary},
            created_utc=stamp,
        )
    )
    return item_id


async def answer(
    db: AsyncSession,
    owner: uuid.UUID,
    item_id: uuid.UUID,
    version: int,
    action: str,
    note: str | None,
) -> None:
    await serialise(db, owner)
    item, row = await current(db, item_id, owner)
    if row.version != version or row.status != "ready" or item.state != "with_mark":
        raise conflict()
    stamp = now()
    data = row.private or {}
    if action == "revise":
        if not note or not note.strip():
            raise HTTPException(422)
        row.status = "revised"
        item.state = "proposed"
        db.add(
            Round(
                item_id=item.id,
                user_id=owner,
                version=version + 1,
                request_id=uuid.uuid4(),
                status="queued",
                created_utc=stamp,
                private={
                    "note": data["note"],
                    "revision": note.strip(),
                    "previous": data["change"],
                },
            )
        )
    elif action == "leave":
        row.status = "left"
        item.state = "dismissed"
        item.closed_utc = stamp
    elif action == "approve":
        row.status = "approved"
        automatic = data["route"] == "automatic" and row.intent in AUTO
        item.lane = "fix_alone" if automatic else "craig"
        item.state = "approved" if automatic else "escalated"
        # source_refs is server-owned and cannot be set by PATCH /ops/items.
        item.source_refs = {
            **item.source_refs,
            "ownerApproval": str(row.id),
            "operation": row.intent,
            "area": data["area"],
            "version": str(row.version),
            "route": item.lane,
            "presentation": data.get("presentation", ""),
        }
    else:
        raise HTTPException(422)
    row.answered_utc = stamp
    item.updated_utc = item.last_seen_utc = stamp


def handed_over(item: Item, row: Round) -> bool:
    """Did the app hand this suggestion to Craig, with nobody able to move it (Batch 410)?

    The task could not show Mark an example (``suggestion_dispatch.hand_over``): the round
    is ``needs_review``, the item ``escalated`` in Craig's lane, and Mark never approved
    anything. A stalled start is not one: its round is still pending, and a late callback
    may yet complete it.
    """

    return (
        item.fingerprint.startswith("point:")
        and item.state == "escalated"
        and item.lane == "craig"
        and not item.source_refs.get("ownerApproval")
        and row.status == "needs_review"
    )


def answer_for_craig(
    item: Item,
    row: Round,
    *,
    outcome: str,
    stamp: datetime,
    batch: str | None = None,
    pr: int | None = None,
    reason: str | None = None,
) -> None:
    """Close a handed-over suggestion with Craig's answer. The caller checks and commits.

    Shipped: the item moves to ``shipped`` and onto What's changed, and his thread shows
    the change as live. Left: the item is dismissed and his thread shows Craig's reason.
    Only the operator command, run as Craig, calls this: the ops feed's token stays
    refused on every Mark's request (``improvement_items.update_item``).
    """

    if not handed_over(item, row) or outcome not in OUTCOMES:
        raise ValueError("not a suggestion handed to Craig")
    answer: dict[str, Any] = {"outcome": outcome, "answeredUtc": stamp.isoformat()}
    refs: dict[str, Any] = {"answeredBy": "craig", "answer": outcome}
    if outcome == "shipped":
        if not batch or not pr:
            raise ValueError("a shipped answer names its batch and pull request")
        answer |= {"batch": batch, "pr": pr}
        refs |= {"batch": batch, "pr": str(pr)}
        item.state = "shipped"
        item.shipped_utc = item.shipped_utc or stamp
    else:
        if not reason:
            raise ValueError("a left answer gives its reason")
        answer["reason"] = reason
        item.state = "dismissed"
        item.closed_utc = stamp
    item.source_refs = {**item.source_refs, **refs}
    item.updated_utc = stamp
    row.status = ANSWERED
    row.answered_utc = stamp
    row.private = {**(row.private or {}), "answer": answer}


def view(item: Item, row: Round) -> dict[str, Any]:
    data = row.private or {}
    status = row.status
    if row.status == "approved":
        status = {
            "shipped": "shipped",
            "verified": "shipped",
            "undone": "undone",
            "escalated": "craig" if item.source_refs.get("route") == "craig" else "held",
        }.get(item.state, "approved")
    answer = data.get("answer") if row.status == ANSWERED else None
    if isinstance(answer, dict):
        # Batch 410: Craig's answer. A left one shows his reason; a shipped one shows the
        # change as live, as a change Mark approved does once it ships.
        if answer.get("outcome") == "left":
            status = "answered"
        else:
            status = "undone" if item.state == "undone" else "shipped"
    if status in PENDING and row.started_utc and now() - row.started_utc > timedelta(minutes=20):
        status = "delayed"
    return {
        **({"answer": answer["reason"]} if status == "answered" and answer else {}),
        "id": str(item.id),
        "source": item.source,
        "version": row.version,
        "status": status,
        "createdUtc": row.created_utc.isoformat() + "Z",
        "coaching": row.intent in {"coaching", "health"},
        **{
            k: data[k]
            for k in (
                "note",
                "revision",
                "finding",
                "change",
                "before",
                "after",
                "route",
                "emphasis",
            )
            if k in data
        },
    }


async def threads(db: AsyncSession, owner: uuid.UUID) -> list[dict[str, Any]]:
    latest = (
        select(Round.id)
        .distinct(Round.item_id)
        .where(Round.user_id == owner)
        .order_by(Round.item_id, Round.version.desc())
    )
    rows = await db.execute(
        select(Item, Round)
        .join(Round)
        .where(Item.user_id == owner, Round.id.in_(latest), Round.private.is_not(None))
        .order_by(Round.created_utc.desc())
    )
    return [view(item, row) for item, row in rows]

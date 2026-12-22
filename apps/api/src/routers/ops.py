"""The loop's private, token-gated feed and item endpoints (Batch 390, Decision #512).

The daily reviewer (Batch 391) reads Mark's recent conversations, reads, ratings and
check-ins here, with the stored packet behind any read, and files findings. The read and write
gates use the same host secret in production (Decision #513). The 14-day limit
applies to feed events and packets, not the separate queue listing.
"""

from __future__ import annotations

import hmac
import json
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.database import get_db
from src.models.operations import ImprovementItem
from src.rate_limit import limiter
from src.services import daily_review as review
from src.services import improvement_items as items
from src.services import whats_changed
from src.services.admin_alerts import LOOP_ALERT_KINDS, admin_alert


class PrivateRoute(APIRoute):
    """FastAPI's normal validation response includes the supplied field values."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def private(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(
                    422, "Invalid ops request. Private evidence belongs in words only."
                ) from None

        return private


router = APIRouter(prefix="/api/v1/ops", tags=["ops"], route_class=PrivateRoute)
log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

PROPOSAL_MAX_BYTES = 16_000


def _token_gate(setting: str) -> Callable[[Request], Awaitable[None]]:
    async def gate(request: Request) -> None:
        expected = str(getattr(settings, setting)).strip()
        if not expected:
            # The feed is off: answer as if the route did not exist.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
        header = request.headers.get("Authorization", "")
        supplied = header[7:].strip() if header.startswith("Bearer ") else ""
        if not supplied or not hmac.compare_digest(supplied.encode(), expected.encode()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized",
                headers={"WWW-Authenticate": "Bearer"},
            )

    return gate


#: Named, so the route-auth inventory can tell machine-token routes from open ones.
read_gate = _token_gate("ops_feed_read_token")
write_gate = _token_gate("ops_feed_write_token")
require_read = Depends(read_gate)
require_write = Depends(write_gate)


def _envelope(data: Any) -> dict[str, Any]:
    return {
        "data": data,
        "meta": {"generatedAtUtc": datetime.now(UTC).isoformat()},
        "errors": [],
    }


class ItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: (
        Literal[
            "new",
            "triaged",
            "proposed",
            "with_mark",
            "approved",
            "building",
            "shipped",
            "verified",
            "undone",
            "escalated",
            "dismissed",
        ]
        | None
    ) = None
    lane: Literal["fix_alone", "mark", "evidence", "craig"] | None = None
    proposal: dict[str, Any] | None = None

    @field_validator("proposal")
    @classmethod
    def _bounded_proposal(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is not None and len(json.dumps(value)) > PROPOSAL_MAX_BYTES:
            raise ValueError("proposal too large")
        return value


@router.get("/review-feed", dependencies=[require_read])
@limiter.limit("60/minute")
async def review_feed(
    request: Request,
    since: datetime | None = None,
    period: Literal["daily", "weekly"] | None = None,
    cursor: str | None = None,
    limit: int = items.FEED_LIMIT_DEFAULT,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    parsed: items.FeedCursor | None = None
    if cursor:
        try:
            parsed = items.FeedCursor.decode(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Bad cursor") from exc
    until = None
    if period:
        now = datetime.now(UTC).replace(tzinfo=None)
        until = review.cutoff(review.review_day(now))
        if since is not None or now < until:
            raise HTTPException(422, "Invalid scheduled window")
        since = until - (timedelta(hours=26) if period == "daily" else timedelta(days=7))
    feed = await items.build_feed(db, since=since, until=until, cursor=parsed, limit=limit)
    return _envelope(feed)


@router.get("/packets/{analysis_id}", dependencies=[require_read])
@limiter.limit("120/minute")
async def read_packet(
    request: Request, analysis_id: uuid.UUID, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    packet = await items.packet_for(db, analysis_id)
    if packet is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return _envelope(packet)


@router.get("/items", dependencies=[require_read])
@limiter.limit("60/minute")
async def read_items(
    request: Request,
    state: Literal["open", "all"] = "open",
    limit: int = items.FEED_LIMIT_DEFAULT,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = await items.list_items(db, open_only=state == "open", limit=limit)
    return _envelope({"items": rows})


@router.post("/items", dependencies=[require_write], status_code=status.HTTP_201_CREATED)
@limiter.limit("30/minute")
async def file_item(
    request: Request, payload: review.ItemIn, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    try:
        detail = await review.event_detail(db, payload)
    except LookupError:
        raise HTTPException(404, "Not Found") from None
    item_id = await items.record(
        db,
        source=payload.source,
        kind=payload.kind,
        summary=f"{review.KINDS[payload.kind]} ({payload.topic})",
        fingerprint=payload.fingerprint,
        detail=detail,
        words=payload.words.model_dump(),
        source_refs={review.EVENT_KEYS[payload.eventType]: str(payload.eventId)},
    )
    await db.commit()
    row = await db.get(ImprovementItem, item_id)
    assert row is not None
    return _envelope({"item": {"id": str(row.id), "source": row.source, "state": row.state}})


@router.post("/review-report", dependencies=[require_write])
@limiter.limit("5/minute")
async def complete_review(
    request: Request, payload: review.Report, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    try:
        outcome = await review.record_report(db, payload, datetime.now(UTC).replace(tzinfo=None))
    except ValueError as exc:
        raise HTTPException(409, "Review not due or already reported") from exc
    await db.commit()
    return _envelope({"status": outcome})


@router.patch("/items/{item_id}", dependencies=[require_write])
@limiter.limit("30/minute")
async def move_item(
    request: Request, item_id: uuid.UUID, payload: ItemPatch, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    before = await db.scalar(
        select(ImprovementItem.state).where(ImprovementItem.id == item_id).with_for_update()
    )
    proposal = payload.proposal
    if payload.state in {"new", "triaged"} or (
        before in {"new", "triaged"} and payload.state is None
    ):
        if payload.state == "triaged" and before not in {None, "new"}:
            raise HTTPException(409, "Only a new item can be triaged here")
        if payload.state != "triaged" or payload.lane is None:
            raise HTTPException(422, "Triage requires a lane and a fixed action")
        try:
            proposal = review.Triage.model_validate(proposal).proposal()
        except ValidationError:
            raise HTTPException(422, "Invalid triage codes") from None
    try:
        row = await items.update_item(
            db, item_id, state=payload.state, lane=payload.lane, proposal=proposal
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found") from exc
    except (items.TransitionError, ValueError) as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await db.commit()
    if payload.state in {"shipped", "undone"} and payload.state != before:
        # Batch 393: Mark hears about every change. A failed push never fails the move.
        try:
            await whats_changed.on_moved(db, row, payload.state)
            await db.commit()
        except Exception:
            await db.rollback()
            log.warning("whats changed notice failed", item_id=str(item_id), exc_info=True)
    await db.refresh(row)
    if payload.state == "triaged":
        return _envelope({"item": {"id": str(row.id), "state": row.state, "lane": row.lane}})
    return _envelope({"item": items.serialize_item(row)})


class AlertIn(BaseModel):
    code: str
    itemId: uuid.UUID | None = None

    @field_validator("code")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in LOOP_ALERT_KINDS:
            raise ValueError("unknown alert")
        return value


@router.post("/alerts", dependencies=[require_write], status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("30/minute")
async def raise_alert(request: Request, payload: AlertIn) -> dict[str, Any]:
    """The loop's ship lane tells Craig (Batch 393): an email and a queue item, as any alert."""

    admin_alert(
        log,
        "loop ship lane alert",
        kind=payload.code,
        artifact=str(payload.itemId) if payload.itemId else "none",
    )
    return _envelope({"alert": payload.code})

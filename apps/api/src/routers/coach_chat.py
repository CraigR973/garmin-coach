"""The one coach conversation, reachable from anywhere — Batch 179.

  GET  /api/v1/coach/messages   — the rolling conversation
  POST /api/v1/coach/messages   — ask, from any surface, with or without a read
  POST /api/v1/coach/messages/{id}/apply-plan-change — apply the change an answer offered
                                   to his proposed plan, with one tap (Batch 324)

``/api/v1/briefs/{analysis_id}/messages`` (Batch 119) still exists and still
returns only the turns asked from that read, because the inline chat on a read
should keep showing that read's own exchange rather than everything Mark has
ever asked. Both endpoints write into the same thread: the difference is the
view, not the storage.

A question may name the read it came from (``analysisId``) or, for the surfaces
that have no ``Analysis`` row at all — Sleep, the breathwork/strength/walking
briefs — just where it came from (``originKind``/``originDate``). Either way it
is a seed for the answer, not a fence around it.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth import CurrentUser
from src.database import get_db
from src.rate_limit import paid_generation_limit
from src.routers.brief_chat import (
    ApiError,
    ApiMeta,
    BriefMessageListEnvelope,
    BriefMessageOut,
    BriefMessageTurnData,
    BriefMessageTurnEnvelope,
    generated_at,
    serialize_message,
)
from src.services.anthropic_text import (
    AnthropicApiError,
    anthropic_http_status,
    anthropic_user_message,
)
from src.services.brief_chat import (
    QUESTION_MAX_LENGTH,
    BriefChatError,
    BriefChatService,
    question_being_answered,
)
from src.services.nudge_alerts import NudgeAlertService

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/coach", tags=["coach-chat"])


def _local_today(timezone_name: str) -> date:
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo("UTC")
    return datetime.now(zone).date()


class CoachMessageInput(BaseModel):
    question: str = Field(..., min_length=1, max_length=QUESTION_MAX_LENGTH)
    #: The read this was asked from, when there is one.
    analysisId: uuid.UUID | None = None
    #: Which surface it was asked from otherwise. An unknown value degrades to
    #: the general origin rather than erroring — and is never interpolated into
    #: the prompt as free text (``chat_context.normalize_origin_kind``).
    originKind: str | None = Field(default=None, max_length=32)
    originDate: date | None = None


class CoachThreadMeta(ApiMeta):
    """Batch 254 (UX241-05): whether an older page exists.

    It rides in ``meta`` rather than changing ``data`` from an array, so the
    envelope shape every client already parses is unchanged — including the schema
    guard Batch 253 put on this exact fetch.
    """

    hasMore: bool = False
    #: Batch 397: his question that is being answered now, so a phone that lost its request,
    #: or its page, shows it as on its way instead of unsent.
    answering: str | None = None


class CoachThreadEnvelope(BriefMessageListEnvelope):
    meta: CoachThreadMeta


@router.get("/messages", response_model=CoachThreadEnvelope)
async def list_coach_messages(
    player: CurrentUser,
    before: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
) -> CoachThreadEnvelope:
    """The rolling conversation, newest window first.

    ``before`` is the id of the oldest message the client already holds; the page
    returned is the window immediately older than it. Without it, the newest
    window — which is what every existing caller gets, unchanged.
    """
    # Read before the messages: a turn is stored before its question stops being answered, so
    # one that is not being answered here is either among the messages or was never stored.
    answering = question_being_answered(player.id)
    page = await BriefChatService(db).thread(player, before=before)
    return CoachThreadEnvelope(
        data=[serialize_message(row) for row in page.messages],
        meta=CoachThreadMeta(
            generatedAtUtc=generated_at(), hasMore=page.has_more, answering=answering
        ),
        errors=[],
    )


@router.post("/messages", response_model=BriefMessageTurnEnvelope)
@paid_generation_limit
async def ask_coach(
    payload: CoachMessageInput,
    request: Request,
    player: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> BriefMessageTurnEnvelope:
    service = BriefChatService(db)
    try:
        turn = await service.ask(
            player,
            question=payload.question,
            analysis_id=payload.analysisId,
            origin_kind=payload.originKind,
            origin_date=payload.originDate,
        )
    except AnthropicApiError as exc:
        # Same handling as the per-read surface (Batch 143): this LLM call runs
        # in-request, so an outage would otherwise surface as an unparseable 500.
        # Batch 248 (AI238-03): alert on every reason, matching the scheduler.
        await NudgeAlertService(db).notify_admin_generation_failure(
            reason=exc.reason, subject_date=_local_today(player.timezone), commit=True
        )
        raise HTTPException(
            status_code=anthropic_http_status(exc.reason),
            detail=anthropic_user_message(exc.reason),
        ) from exc
    except BriefChatError as exc:
        # Batch 248 (AI238-11): ``BriefChatError`` is the *other* way this call
        # fails — a missing API key, or a response the boundary could not parse
        # into text — and nothing caught it. It escaped to a bare 500 whose
        # plain-text body the web client cannot parse, which is exactly the
        # regression Batch 143 closed for ``AnthropicApiError`` and left open
        # here. Same shape of answer: a real JSON body, and the operator told.
        log.exception("brief chat failed", profile_id=str(player.id))
        await NudgeAlertService(db).notify_admin_generation_failure(
            reason="chat_error", subject_date=_local_today(player.timezone), commit=True
        )
        raise HTTPException(
            status_code=502,
            detail=anthropic_user_message("chat_error"),
        ) from exc
    return BriefMessageTurnEnvelope(
        data=BriefMessageTurnData(
            userMessage=serialize_message(turn.user_message),
            assistantMessage=serialize_message(turn.assistant_message),
        ),
        meta=ApiMeta(generatedAtUtc=generated_at()),
        errors=[],
    )


class AppliedPlanChangeEnvelope(BaseModel):
    data: BriefMessageOut
    meta: ApiMeta
    errors: list[ApiError]


@router.post("/messages/{message_id}/apply-plan-change", response_model=AppliedPlanChangeEnvelope)
async def apply_plan_change(
    message_id: uuid.UUID,
    player: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> AppliedPlanChangeEnvelope:
    """His one tap on a change the coach offered: no model call, so no paid-generation limit."""
    message = await BriefChatService(db).apply_plan_change(player, message_id)
    return AppliedPlanChangeEnvelope(
        data=serialize_message(message),
        meta=ApiMeta(generatedAtUtc=generated_at()),
        errors=[],
    )


__all__ = ["AppliedPlanChangeEnvelope", "CoachMessageInput", "router"]

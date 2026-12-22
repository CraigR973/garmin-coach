"""Private review vocabulary and evidence of coverage. No review text in job_runs."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Analysis, BriefMessage, Feedback, ManualEntry
from src.models.operations import ImprovementItem, JobRun
from src.services import improvement_items as items
from src.services.job_runs import scheduled_window

JOB = "daily-review"
LONDON = ZoneInfo("Europe/London")
KINDS = {
    "figure_mismatch": "Figure mismatch",
    "app_words": "Internal wording",
    "surface_disagreement": "Conflicting displays",
    "unanswered": "Unanswered question",
    "floor_breach": "Coaching rule",
    "symptom_notice_missing": "Missing notice",
    "pattern": "Recurring feedback",
    "other": "Other finding",
}
ACTIONS = {
    "correct": "Correct calculation",
    "align": "Align displays",
    "clarify": "Clarify wording",
    "answer": "Address question",
    "reinforce": "Enforce safeguard",
    "investigate": "Investigate",
    "consult": "Seek owner decision",
    "verify": "Verify evidence",
}
TOPICS = frozenset(
    {
        "baseline",
        "time",
        "duration",
        "plan",
        "weather",
        "sleep",
        "activity",
        "recovery",
        "safety",
        "display",
        "chat",
        "delivery",
        "other",
    }
)
EVENT_KEYS = {
    "read": "analysisId",
    "chat": "messageId",
    "rating": "ratingId",
    "checkIn": "entryId",
    "jobOutcome": "jobRunId",
    "item": "itemId",
}


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    loop: str = Field(min_length=1, max_length=items.WORDS_MAX)


class ItemIn(BaseModel):
    """Only words.loop can contain free text. Never echo it in the write response."""

    model_config = ConfigDict(extra="forbid")
    source: Literal["review", "suggestion"]
    kind: str
    topic: str
    eventType: str
    eventId: uuid.UUID
    slot: int = Field(default=1, strict=True, ge=1, le=30)
    words: Evidence

    @field_validator("kind", "topic", "eventType")
    @classmethod
    def known_code(cls, value: str, info: ValidationInfo) -> str:
        options = {"kind": KINDS, "topic": TOPICS, "eventType": EVENT_KEYS}
        if value not in options[str(info.field_name)]:
            raise ValueError("unknown review code")
        return value

    @property
    def fingerprint(self) -> str:
        return f"{self.source}:{self.kind}:{self.eventType}:{self.eventId}:{self.topic}:{self.slot}"


async def event_detail(session: AsyncSession, finding: ItemIn) -> dict[str, str]:
    """Only an actual recent feed event can become a reference."""
    floor = items.window_start()
    detail = {"reason": finding.topic}
    ident = finding.eventId
    if finding.eventType == "read":
        context = (
            await session.execute(
                select(Analysis.analysis_type, Analysis.subject_date).where(
                    Analysis.id == ident,
                    Analysis.created_at >= floor,
                    Analysis.analysis_type.in_(items.REVIEWED_ANALYSIS_TYPES),
                )
            )
        ).one_or_none()
        if context is None:
            raise LookupError
        detail.update(
            analysis_type=context.analysis_type, subject_date=context.subject_date.isoformat()
        )
        return detail
    if finding.eventType == "chat" and str(ident) in await items.private_thread_ids(session):
        raise LookupError
    source = {
        "chat": select(BriefMessage.id).where(
            BriefMessage.id == ident, BriefMessage.created_utc >= floor
        ),
        "rating": select(Feedback.id).where(Feedback.id == ident, Feedback.created_utc >= floor),
        "checkIn": select(ManualEntry.id).where(
            ManualEntry.id == ident, ManualEntry.entry_at_utc >= floor
        ),
        "jobOutcome": select(JobRun.id).where(
            JobRun.id == ident,
            JobRun.started_at_utc >= floor,
            JobRun.status.in_(("degraded", "failed")),
        ),
        "item": select(ImprovementItem.id).where(
            ImprovementItem.id == ident,
            ImprovementItem.updated_utc >= floor,
            ~ImprovementItem.fingerprint.startswith("point:"),
        ),
    }
    if await session.scalar(source[finding.eventType]) is None:
        raise LookupError
    return detail


class Triage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    confidence: Literal["high", "medium", "low"]

    def proposal(self) -> dict[str, str]:
        return {
            "action": self.action,
            "wouldDo": ACTIONS[self.action],
            "why": "See private evidence",
            "confidence": self.confidence,
        }

    @field_validator("action")
    @classmethod
    def known_action(cls, value: str) -> str:
        if value not in ACTIONS:
            raise ValueError("unknown review action")
        return value


Count = Annotated[int, Field(strict=True, ge=0, le=100_000)]


class Report(BaseModel):
    """The reviewer sends actual counts, never identifiers or explanations."""

    model_config = ConfigDict(extra="forbid")
    reads: Count
    packets: Count
    chats: Count
    answers: Count
    ratings: Count
    checkIns: Count
    findings: Count
    skipped: Count
    blocked: Count
    weekly: bool = Field(strict=True)


def cutoff(day: date) -> datetime:
    return datetime.combine(day, time(21, 30), LONDON).astimezone(UTC).replace(tzinfo=None)


def review_day(now: datetime) -> date:
    return now.replace(tzinfo=UTC).astimezone(LONDON).date()


async def expected(session: AsyncSession, end: datetime, now: datetime) -> dict[str, int]:
    """Use the same private exclusions and half-open interval as the scheduled feed."""
    start = end - timedelta(hours=26)
    private = await items.private_thread_ids(session)
    reads, packets = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(
                    Analysis.context_packet.is_not(None),
                    Analysis.context_packet != {},
                ),
            ).where(
                Analysis.created_at >= start,
                Analysis.created_at < end,
                Analysis.analysis_type.in_(items.REVIEWED_ANALYSIS_TYPES),
            )
        )
    ).one()
    chats, answers = (
        await session.execute(
            select(func.count(), func.count().filter(BriefMessage.role == "assistant")).where(
                BriefMessage.created_utc >= start,
                BriefMessage.created_utc < end,
                BriefMessage.id.not_in([uuid.UUID(k) for k in private if k != "None"]),
            )
        )
    ).one()
    ratings = await session.scalar(
        select(func.count())
        .select_from(Feedback)
        .where(Feedback.created_utc >= start, Feedback.created_utc < end)
    )
    entries = await session.scalar(
        select(func.count())
        .select_from(ManualEntry)
        .where(ManualEntry.entry_at_utc >= start, ManualEntry.entry_at_utc < end)
    )
    filed = await session.scalar(
        select(func.count())
        .select_from(ImprovementItem)
        .where(
            ImprovementItem.source.in_(("review", "suggestion")),
            ~ImprovementItem.fingerprint.startswith("point:"),
            ImprovementItem.last_seen_utc >= end,
            ImprovementItem.last_seen_utc <= now,
        )
    )
    return {
        "reads": reads,
        "packets": packets,
        "chats": chats,
        "answers": answers,
        "ratings": ratings or 0,
        "checkIns": entries or 0,
        "findings": filed or 0,
    }


async def record_report(session: AsyncSession, report: Report, now: datetime) -> str:
    """One immutable receipt per London day. Missing or failed filings cannot read clean."""
    day = review_day(now)
    end = cutoff(day)
    if now < end:
        raise ValueError("Review not due")
    targets = await expected(session, end, now)
    pending = await session.scalar(
        select(func.count())
        .select_from(ImprovementItem)
        .where(
            ImprovementItem.state == "new",
            ~ImprovementItem.fingerprint.startswith("point:"),
            (ImprovementItem.first_seen_utc < end)
            | (
                ImprovementItem.source.in_(("review", "suggestion"))
                & (ImprovementItem.first_seen_utc <= now)
            ),
        )
    )
    counts = {key: int(value) for key, value in report.model_dump().items()}
    mismatch = any(counts[key] != value for key, value in targets.items())
    degraded = bool(
        mismatch
        or pending
        or report.skipped
        or report.blocked
        or report.packets > 30
        or report.weekly != (day.weekday() == 6)
    )
    lo, hi = scheduled_window(JOB, now)
    status = "degraded" if degraded else "succeeded"
    receipt = uuid.uuid5(uuid.NAMESPACE_URL, f"garmin-coach/{JOB}/{day}")
    statement = (
        insert(JobRun)
        .values(
            id=receipt,
            job_name=JOB,
            scheduled_window_start_utc=lo,
            scheduled_window_end_utc=hi,
            started_at_utc=now,
            finished_at_utc=now,
            status=status,
            reason="review_incomplete" if degraded else None,
            counters={
                **counts,
                "pending": pending or 0,
                **{f"expected_{key}": value for key, value in targets.items()},
            },
        )
        .on_conflict_do_nothing(index_elements=[JobRun.id])
        .returning(JobRun.id)
    )
    if await session.scalar(statement) is None:
        raise ValueError("Review already reported")
    return status

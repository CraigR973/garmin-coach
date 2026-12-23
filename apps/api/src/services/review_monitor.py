"""On-demand evidence checks. Never write a job outcome or feed the rollback watch."""

from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.operations import JobRun
from src.services import daily_review

REVIEW = daily_review.JOB
DIGEST = "weekly-ops-digest"
_FIRST = {REVIEW: date(2026, 12, 22), DIGEST: date(2026, 12, 27)}
_TOTALS = ("reads", "packets", "chats", "answers", "ratings", "checkIns", "findings")


def _count(values: Mapping[str, object], key: str) -> int | None:
    value = values.get(key)
    return value if type(value) is int and value >= 0 else None


def complete(job: str, day: date, status: str, values: object) -> bool:
    if status != "succeeded" or not isinstance(values, dict):
        return False
    if job == DIGEST:
        parts = _count(values, "parts")
        return (
            parts is not None
            and parts > 0
            and _count(values, "sent") == parts
            and _count(values, "ci_incomplete") == 0
            and _count(values, "ci_checked") is not None
            and _count(values, "ci_failed_deployments") is not None
        )

    if job != REVIEW or _count(values, "weekly") != int(day.weekday() == 6):
        return False
    for key in _TOTALS:
        count = _count(values, key)
        if count is None or count > 100_000 or count != _count(values, f"expected_{key}"):
            return False
    return (
        values["packets"] <= min(30, values["reads"])
        and values["answers"] <= values["chats"]
        and all(_count(values, key) == 0 for key in ("pending", "blocked", "skipped"))
    )


def _utc(day: date, at: time) -> datetime:
    return datetime.combine(day, at, daily_review.LONDON).astimezone(UTC).replace(tzinfo=None)


async def healthy(session: AsyncSession, job: str, now: datetime) -> bool:
    """Naive UTC, as stored. Keep the previous result until a new receipt or deadline."""
    day = daily_review.review_day(now)
    if job == DIGEST:
        day -= timedelta(days=(day.weekday() + 1) % 7)
    cadence = timedelta(days=7 if job == DIGEST else 1)
    for candidate in (day, day - cadence):
        if candidate < _FIRST[job]:
            return True  # No obligation under this contract yet.
        start = _utc(candidate, time(19)) if job == DIGEST else daily_review.cutoff(candidate)
        if now < start:
            continue
        # Only a run started in this London evening can satisfy the obligation.
        # A digest finishing after midnight still belongs to its Sunday start.
        rows = (
            await session.execute(
                select(JobRun.status, JobRun.counters)
                .where(
                    JobRun.job_name == job,
                    JobRun.started_at_utc >= start,
                    JobRun.started_at_utc < _utc(candidate + timedelta(days=1), time()),
                    JobRun.finished_at_utc <= now,
                )
                .order_by(JobRun.started_at_utc.desc(), JobRun.finished_at_utc.desc())
                .limit(2)
            )
        ).all()
        if rows:
            if job == REVIEW and len(rows) != 1:
                return False
            return complete(job, candidate, rows[0].status, rows[0].counters)
        if now >= start + timedelta(minutes=75 if job == DIGEST else 45):
            return False
    return False


class PollHistory:
    """Traffic hint only. One production worker. Restart grants one fresh grace period."""

    def __init__(self) -> None:
        self._last = dict.fromkeys((REVIEW, DIGEST), monotonic())

    def observe(self, job: str, user_agent: str) -> None:
        if "uptimerobot" in user_agent.lower():
            self._last[job] = monotonic()

    def current(self) -> bool:
        return monotonic() - min(self._last.values()) < 30 * 60

"""What's changed: every change the app makes to itself, told to Mark (Batch 393).

G14 stage 5 (Decision #529): Mark hears about every change. A queue item that moves to
``shipped`` (the loop's ship lane merged its fix, or Craig shipped one against it)
becomes an entry on the What's changed page. A change he would notice, or one he asked
for, is pushed to him at once; the rest (technical faults behind the scenes) go into one
push on Sundays, sent with Craig's weekly digest. If a change is taken back out after he
was told of it, he is told that too.

Batch 411 (Decision #538): these pushes keep quiet hours, 22:00 to 07:00 in his own
timezone, unless he has set quiet hours of his own. What they hold overnight is told at
07:15 London (``morning_push``): a change as it would have been at once, a change taken
back out as the same notice.

Every sentence here is Mark-facing and fixed. An entry is put together from these words,
the item's kind and source, and dates, never from a model's text, so nothing reaches him
that Craig has not read (the words: ``docs/drafts/2026-12-09-batch-393-wording.md``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.operations import ImprovementItem
from src.models.profile import Profile
from src.services.push_notification_service import (
    QuietWindow,
    is_quiet_for,
    send_notification,
)

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

PAGE_URL: Final = "/changes"
PUSH_TAG: Final = "whats-changed"
ENTRIES_MAX: Final = 50
#: The Sunday push gathers what shipped in the last eight days and was not yet told.
WEEKLY_WINDOW: Final = timedelta(days=8)
#: Batch 411: quiet hours for these pushes when he has set none (local time). Before
#: it, a change shipped in the night reached his phone in the night.
QUIET_HOURS_DEFAULT: Final[QuietWindow] = (time(22, 0), time(7, 0))
#: The morning push looks back a day: what the night held. Older is Sunday's, as ever.
HELD_WINDOW: Final = timedelta(days=1)

# -- The words (Mark-facing: Craig signs these off) ----------------------------------------

PAGE_TITLE: Final = "What's changed"
PAGE_INTRO: Final = "Every fix the app makes to itself, newest first."
PAGE_EMPTY: Final = "Nothing yet. When the app fixes something, it will show here."
PUSH_TITLE: Final = "What's changed"

#: Where a fault showed, from the read it was found in.
SURFACES: Final[Mapping[str, str]] = {
    "morning": "morning brief",
    "post_workout": "ride read",
    "post_strength": "strength session read",
    "post_walk": "walk read",
    "post_flexibility": "stretching read",
    "weekly_review": "weekly review",
    "monthly_review": "monthly review",
}
CHAT_SURFACE: Final = "coach chat"
APP_SURFACE: Final = "app"

#: What a background job does for him, for a fault found in it.
JOB_SURFACES: Final[Mapping[str, str]] = {
    "morning-sync": "your morning data coming in",
    "activity-poll": "your sessions coming in from Garmin",
    "post-workout-backstop": "your session reads",
    "hive-poll": "your bedroom temperature readings",
    "fan-control": "the bedroom fan",
    "wake-check": "spotting when you wake up",
    "evening-alerts": "your evening reminders",
    "evening-nudge": "your evening reminders",
    "autopush": "your rides reaching Zwift",
    "intervals-rail": "your rides reaching Zwift",
    "delivery_rail": "your rides reaching Zwift",
    "weekly-review": "your weekly review",
    "longitudinal-analysis": "your long-term trends",
    "baseline-refresh": "your usual ranges",
    "generation_failure": "your reads being written",
    "brief_check": "the checks on your reads",
}
JOB_SURFACE_DEFAULT: Final = "the app's work in the background"

#: What changed, for the kinds of fault he would see himself.
WHAT_BY_KIND: Final[Mapping[str, str]] = {
    "figure_mismatch": "A figure in your {surface} now matches your watch data.",
    "surface_disagreement": "Your {surface} now gives the same figure as the rest of the app.",
    "unanswered": "The coach chat now answers the question you asked.",
    "app_words": "Your {surface} no longer uses the app's own jargon.",
    "floor_breach": "Your {surface} is now more careful.",
    "symptom_notice_missing": "Your {surface} is now more careful when you say you feel unwell.",
}
WHAT_YOU_RAISED: Final = "What you pointed out about your {surface} is fixed."
WHAT_SUGGESTED: Final = "The change the app suggested for your {surface} is done."
WHAT_BEHIND_THE_SCENES: Final = "A fault behind the scenes with {job} is fixed."

#: Who found it, and when.
WHY_BY_SOURCE: Final[Mapping[str, str]] = {
    "correction": "You raised it on {date}.",
    "dispute": "You raised it on {date}.",
    "pass_on": "You raised it with the coach on {date}.",
    "suggestion": "The app's weekly check suggested it on {date}.",
    "review": "The app's daily check spotted it on {date}.",
    "alert": "The app's own monitoring spotted it on {date}.",
    "job_outcome": "The app's own monitoring spotted it on {date}.",
}
WHY_DEFAULT: Final = "Spotted on {date}."
UNDONE: Final = "Taken back out on {date}: it caused a problem, so things are back as they were."

UNDO_PUSH: Final = "A recent fix caused a problem, so it has been taken back out. Tap to see."
#: Also carries a change he would have been told of at once, had quiet hours not held it.
WEEKLY_PUSH: Final = "This week the app fixed {count}. Tap to see what."
_COUNT_WORDS: Final = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")

#: The sources where he raised the fault himself.
ASKED: Final = frozenset({"correction", "dispute", "pass_on"})
#: The weekly check's proposals: about what he sees, so he is told of them at once too.
SUGGESTED: Final = "suggestion"


def every_sentence() -> tuple[str, ...]:
    """Every fixed sentence, for the word checks and the sign-off draft."""

    return (
        PAGE_TITLE,
        PAGE_INTRO,
        PAGE_EMPTY,
        PUSH_TITLE,
        *WHAT_BY_KIND.values(),
        WHAT_YOU_RAISED,
        WHAT_SUGGESTED,
        WHAT_BEHIND_THE_SCENES,
        *WHY_BY_SOURCE.values(),
        WHY_DEFAULT,
        UNDONE,
        UNDO_PUSH,
        WEEKLY_PUSH,
    )


# -- Putting an entry together ----------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    id: str
    shipped_utc: datetime
    date: str
    what: str
    why: str
    undone: str | None


def _zone(timezone_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name or "Europe/London")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Europe/London")


def day_label(moment: datetime, zone: ZoneInfo) -> str:
    """``9 Dec``: the day in his own timezone."""

    local = moment.replace(tzinfo=UTC).astimezone(zone) if moment.tzinfo is None else moment
    local = local.astimezone(zone)
    return f"{local.day} {local:%b}"


def surface(item: ImprovementItem) -> str:
    analysis_type = str((item.detail or {}).get("analysis_type") or "")
    if analysis_type in SURFACES:
        return SURFACES[analysis_type]
    if item.fingerprint.startswith("point:"):
        # Batch 410: a point Mark passed on through the coach (Batch 392) carries the chat
        # turn's id, but what he pointed out is about his app, not about the chat.
        return APP_SURFACE
    if (item.source_refs or {}).get("messageId") or item.kind == "unanswered":
        return CHAT_SURFACE
    return APP_SURFACE


def noticeable(item: ImprovementItem) -> bool:
    """Would he see this change himself, or did he ask for it? Then he is told at once."""

    return item.source in ASKED or item.source == SUGGESTED or item.kind in WHAT_BY_KIND


def what(item: ImprovementItem) -> str:
    if item.kind in WHAT_BY_KIND:
        return WHAT_BY_KIND[item.kind].format(surface=surface(item))
    if item.source in ASKED or item.fingerprint.startswith("point:"):
        return WHAT_YOU_RAISED.format(surface=surface(item))
    if item.source == SUGGESTED:
        return WHAT_SUGGESTED.format(surface=surface(item))
    job = str((item.detail or {}).get("job") or item.kind)
    return WHAT_BEHIND_THE_SCENES.format(job=JOB_SURFACES.get(job, JOB_SURFACE_DEFAULT))


def why(item: ImprovementItem, zone: ZoneInfo) -> str:
    template = WHY_BY_SOURCE.get(item.source, WHY_DEFAULT)
    if item.source == SUGGESTED and item.fingerprint.startswith("point:"):
        template = WHY_BY_SOURCE["correction"]
    return template.format(date=day_label(item.first_seen_utc, zone))


def describe(item: ImprovementItem, zone: ZoneInfo) -> Entry:
    shipped = item.shipped_utc or item.updated_utc
    undone = None
    if item.state == "undone":
        undone = UNDONE.format(date=day_label(item.closed_utc or item.updated_utc, zone))
    return Entry(
        id=str(item.id),
        shipped_utc=shipped,
        date=day_label(shipped, zone),
        what=what(item),
        why=why(item, zone),
        undone=undone,
    )


def count_words(count: int) -> str:
    noun = "fault" if count == 1 else "faults"
    number = _COUNT_WORDS[count - 1] if 1 <= count <= len(_COUNT_WORDS) else str(count)
    return f"{number} {noun}"


# -- Reading and telling ----------------------------------------------------------------------


async def entries(
    session: AsyncSession, *, timezone_name: str | None, limit: int = ENTRIES_MAX
) -> list[Entry]:
    rows = await session.scalars(
        select(ImprovementItem)
        .where(ImprovementItem.shipped_utc.is_not(None))
        .order_by(ImprovementItem.shipped_utc.desc(), ImprovementItem.id)
        .limit(limit)
    )
    zone = _zone(timezone_name)
    return [describe(row, zone) for row in rows]


async def _recipients(session: AsyncSession) -> Sequence[Profile]:
    rows = await session.scalars(
        select(Profile).where(Profile.is_active.is_(True), Profile.deleted_at.is_(None))
    )
    return list(rows)


async def _push(session: AsyncSession, profile: Profile, body: str, now: datetime) -> int:
    return await send_notification(
        session,
        profile.id,
        PUSH_TITLE,
        body,
        data={"url": PAGE_URL},
        tag=PUSH_TAG,
        timezone_name=profile.timezone,
        now_utc=now,
        quiet_default=QUIET_HOURS_DEFAULT,
    )


async def _push_everyone(session: AsyncSession, body: str, now: datetime) -> int:
    sent = 0
    for profile in await _recipients(session):
        sent += await _push(session, profile, body, now)
    return sent


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)


async def on_moved(
    session: AsyncSession, item: ImprovementItem, state: str, *, now: datetime | None = None
) -> int:
    """Tell him of a change that just went live, or was just taken back out.

    A change he would notice is pushed at once and marked told; a technical one waits
    for Sunday. If no push went out (quiet hours, no phone signed up), it is not marked,
    so the next morning's push (``morning_push``) or Sunday's still carries it. Returns
    the pushes sent. The caller commits.
    """

    moment = _now(now)
    if state == "shipped" and item.notified_utc is None and noticeable(item):
        sent = await _push_everyone(session, what(item), moment)
        if sent:
            item.notified_utc = moment
        return sent
    if state == "undone" and item.notified_utc is not None:
        return await _push_everyone(session, UNDO_PUSH, moment)
    return 0


async def weekly_push(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Sunday's one push for the week's changes he has not yet been told of."""

    moment = _now(now)
    rows = list(
        await session.scalars(
            select(ImprovementItem).where(
                ImprovementItem.shipped_utc >= moment - WEEKLY_WINDOW,
                ImprovementItem.notified_utc.is_(None),
                ImprovementItem.state.in_(("shipped", "verified")),
            )
        )
    )
    if not rows:
        return 0
    sent = await _push_everyone(session, WEEKLY_PUSH.format(count=count_words(len(rows))), moment)
    if sent:
        for row in rows:
            row.notified_utc = moment
    log.info("whats changed weekly push", changes=len(rows), sent=sent)
    return sent


async def morning_push(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Tell him, once quiet hours are over, what they held overnight (Batch 411).

    A change he would notice, shipped in the last day and not yet told, is pushed as it
    would have been at once, and marked told; a technical one still waits for Sunday. A
    change taken back out in the last day, after he was told of it, is told with the
    same notice if his quiet hours (or the default) were on when it was taken out: at
    any other time it was told then. Returns the pushes sent. The caller commits.
    """

    moment = _now(now)
    since = moment - HELD_WINDOW
    sent = 0
    held = await session.scalars(
        select(ImprovementItem)
        .where(
            ImprovementItem.shipped_utc >= since,
            ImprovementItem.notified_utc.is_(None),
            ImprovementItem.state.in_(("shipped", "verified")),
        )
        .order_by(ImprovementItem.shipped_utc, ImprovementItem.id)
    )
    for item in list(held):
        if not noticeable(item):
            continue
        pushed = await _push_everyone(session, what(item), moment)
        if pushed:
            item.notified_utc = moment
        sent += pushed
    undone = list(
        await session.scalars(
            select(ImprovementItem).where(
                ImprovementItem.state == "undone",
                ImprovementItem.notified_utc.is_not(None),
                ImprovementItem.closed_utc >= since,
            )
        )
    )
    if undone:
        for profile in await _recipients(session):
            for item in undone:
                if item.closed_utc is None:
                    continue
                if await is_quiet_for(
                    session,
                    profile.id,
                    timezone_name=profile.timezone,
                    at_utc=item.closed_utc,
                    quiet_default=QUIET_HOURS_DEFAULT,
                ):
                    sent += await _push(session, profile, UNDO_PUSH, moment)
                    break  # one notice says it for every change taken out
    log.info("whats changed morning push", held=sent)
    return sent

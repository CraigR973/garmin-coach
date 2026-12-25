"""Batch 411 (Decision #538): What's changed keeps quiet hours, and tells him in the morning.

A change shipped in the night once reached Mark's phone in the night: quiet hours exist,
but only on a preferences row, and he has none. What's changed now holds its pushes from
22:00 to 07:00 in his own timezone unless he has set quiet hours of his own, and at 07:15
London tells him what they held: a change as it would have been at once, a change taken
back out as the same notice. Every other push keeps its own rules.

Times are invented; London is on GMT in December, so a UTC time here is his local time.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src import run_scheduled, scheduler
from src.config import settings
from src.models.notification import NotificationPreferences, PushSubscription
from src.models.operations import ImprovementItem
from src.models.profile import Profile, UserRole
from src.services import job_ledger_freshness, job_runs, whats_changed
from src.services.push_notification_service import quiet_window, send_notification

NIGHT = datetime(2026, 3, 10, 0, 14)  # 00:14 London (GMT)
MORNING = datetime(2026, 3, 10, 7, 15)  # the morning push
DAY_BEFORE = datetime(2026, 3, 9, 15, 0)  # 15:00 the afternoon before
DEFAULT = whats_changed.QUIET_HOURS_DEFAULT


def _prefs(start: time | None = None, end: time | None = None) -> NotificationPreferences:
    prefs = MagicMock(spec=NotificationPreferences)
    prefs.global_mute = False
    prefs.quiet_hours_start = datetime.combine(datetime(2000, 1, 1), start) if start else None
    prefs.quiet_hours_end = datetime.combine(datetime(2000, 1, 1), end) if end else None
    prefs.push_reads = prefs.push_bedroom = prefs.push_reviews = True
    return prefs


# -- Whose quiet hours ------------------------------------------------------------------------


def test_the_default_is_ten_at_night_to_seven_in_the_morning() -> None:
    assert DEFAULT == (time(22, 0), time(7, 0))


def test_his_own_quiet_hours_replace_the_default_and_a_row_without_them_does_not() -> None:
    assert quiet_window(None, DEFAULT) == DEFAULT
    # Opening the settings page writes a row with no quiet hours: that is not a choice.
    assert quiet_window(_prefs(), DEFAULT) == DEFAULT
    assert quiet_window(_prefs(time(23, 30)), DEFAULT) == DEFAULT
    assert quiet_window(_prefs(time(1, 0), time(5, 0)), DEFAULT) == (time(1, 0), time(5, 0))
    # A push with no default of its own keeps today's rule: his hours, or none.
    assert quiet_window(None) is None
    assert quiet_window(_prefs()) is None


def _session(prefs: NotificationPreferences | None, subscriptions: list[Any]) -> AsyncMock:
    session = AsyncMock()
    session.execute.side_effect = [
        MagicMock(scalar_one_or_none=MagicMock(return_value=prefs)),
        MagicMock(
            scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=subscriptions)))
        ),
    ]
    return session


def _subscription() -> MagicMock:
    sub = MagicMock(spec=PushSubscription)
    sub.id = uuid.uuid4()
    sub.subscription = {
        "endpoint": "https://push.example/411",
        "keys": {"auth": "a", "p256dh": "b"},
    }
    sub.failed_send_count = 0
    return sub


@pytest.fixture
def _vapid() -> Iterator[MagicMock]:
    with (
        patch.object(settings, "vapid_private_key", "private"),
        patch.object(settings, "vapid_public_key", "public"),
        patch("src.services.push_notification_service._send_push_sync") as sent,
    ):
        yield sent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prefs", "default", "moment", "delivered"),
    [
        # No row: the default holds the night and lets the day through.
        (None, DEFAULT, NIGHT, 0),
        (None, DEFAULT, datetime(2026, 3, 10, 22, 0), 0),
        (None, DEFAULT, datetime(2026, 3, 10, 7, 0), 1),
        (None, DEFAULT, datetime(2026, 3, 10, 12, 0), 1),
        # A row with no quiet hours still has the default.
        (_prefs(), DEFAULT, NIGHT, 0),
        # His own hours, once set, are the ones that hold it.
        (_prefs(time(1, 0), time(5, 0)), DEFAULT, NIGHT, 1),
        (_prefs(time(1, 0), time(5, 0)), DEFAULT, datetime(2026, 3, 10, 2, 0), 0),
        # Every other push: no default, so the night goes through as before.
        (None, None, NIGHT, 1),
        (_prefs(), None, NIGHT, 1),
    ],
)
async def test_a_push_keeps_the_default_only_when_he_has_no_quiet_hours(
    _vapid: MagicMock,
    prefs: NotificationPreferences | None,
    default: Any,
    moment: datetime,
    delivered: int,
) -> None:
    session = _session(prefs, [_subscription()])
    sent = await send_notification(
        session,
        uuid.uuid4(),
        "What's changed",
        "Body",
        timezone_name="Europe/London",
        now_utc=moment,
        quiet_default=default,
    )
    assert sent == delivered
    assert _vapid.call_count == delivered


@pytest.mark.asyncio
async def test_the_default_follows_his_own_timezone(_vapid: MagicMock) -> None:
    # 06:30 UTC is 22:30 in Los Angeles in March (PDT): his night, not London's.
    session = _session(None, [_subscription()])
    sent = await send_notification(
        session,
        uuid.uuid4(),
        "What's changed",
        "Body",
        timezone_name="America/Los_Angeles",
        now_utc=datetime(2026, 3, 10, 6, 30),
        quiet_default=DEFAULT,
    )
    assert sent == 0


# -- What's changed holds the night, and tells him in the morning -------------------------------


def _factory(db_conn: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


async def _mark(session: AsyncSession, *, own: tuple[time, time] | None = None) -> Profile:
    user = Profile(
        id=uuid.uuid4(),
        display_name=f"Quiet {uuid.uuid4().hex[:8]}",
        role=UserRole.admin,
        timezone="Europe/London",
        is_active=True,
    )
    session.add(user)
    await session.flush()
    session.add(
        PushSubscription(
            user_id=user.id,
            subscription={"endpoint": f"https://push.example/{user.id}", "keys": {}},
            is_active=True,
        )
    )
    if own is not None:
        session.add(
            NotificationPreferences(
                user_id=user.id,
                quiet_hours_start=datetime.combine(datetime(2000, 1, 1), own[0]),
                quiet_hours_end=datetime.combine(datetime(2000, 1, 1), own[1]),
            )
        )
    await session.flush()
    return user


def _item(**fields: Any) -> ImprovementItem:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "source": "correction",
        "kind": "feedback_summary",
        "fingerprint": f"fp:{uuid.uuid4()}",
        "state": "shipped",
        "lane": "fix_alone",
        "summary": "An invented fault for the quiet-hours tests",
        "detail": {"analysis_type": "morning"},
        "source_refs": {},
        "occurrences": 1,
        "first_seen_utc": NIGHT - timedelta(days=2),
        "last_seen_utc": NIGHT - timedelta(days=2),
        "updated_utc": NIGHT,
        "shipped_utc": NIGHT,
    }
    values.update(fields)
    return ImprovementItem(**values)


def _bodies(sent: MagicMock) -> list[str]:
    return [json.loads(call.args[1])["body"] for call in sent.call_args_list]


@pytest.mark.asyncio
async def test_a_change_shipped_in_the_night_is_told_in_the_morning_once(
    db_conn: AsyncConnection, _vapid: MagicMock
) -> None:
    async with _factory(db_conn)() as session:
        await _mark(session)
        item = _item()
        session.add(item)
        await session.flush()

        assert await whats_changed.on_moved(session, item, "shipped", now=NIGHT) == 0
        assert item.notified_utc is None and _vapid.call_count == 0

        assert await whats_changed.morning_push(session, now=MORNING) == 1
        assert _bodies(_vapid) == ["What you pointed out about your morning brief is fixed."]
        assert item.notified_utc == MORNING

        # Told once: the next morning, and Sunday, have nothing left to say about it.
        assert await whats_changed.morning_push(session, now=MORNING + timedelta(days=1)) == 0
        assert await whats_changed.weekly_push(session, now=MORNING + timedelta(days=5)) == 0
        assert _vapid.call_count == 1


@pytest.mark.asyncio
async def test_a_change_shipped_by_day_is_still_told_at_once(
    db_conn: AsyncConnection, _vapid: MagicMock
) -> None:
    async with _factory(db_conn)() as session:
        await _mark(session)
        item = _item(shipped_utc=DAY_BEFORE)
        session.add(item)
        await session.flush()
        assert await whats_changed.on_moved(session, item, "shipped", now=DAY_BEFORE) == 1
        assert item.notified_utc == DAY_BEFORE
        assert await whats_changed.morning_push(session, now=MORNING) == 0
        assert _vapid.call_count == 1


@pytest.mark.asyncio
async def test_the_morning_push_leaves_what_sunday_tells_and_what_is_older(
    db_conn: AsyncConnection, _vapid: MagicMock
) -> None:
    async with _factory(db_conn)() as session:
        await _mark(session)
        technical = _item(source="job_outcome", kind="morning-sync", detail={})
        older = _item(shipped_utc=MORNING - timedelta(days=3))
        told = _item(notified_utc=NIGHT)
        session.add_all([technical, older, told])
        await session.flush()
        assert await whats_changed.morning_push(session, now=MORNING) == 0
        assert technical.notified_utc is None and older.notified_utc is None
        assert _vapid.call_count == 0


@pytest.mark.asyncio
async def test_a_change_taken_back_out_in_the_night_is_told_in_the_morning(
    db_conn: AsyncConnection, _vapid: MagicMock
) -> None:
    async with _factory(db_conn)() as session:
        await _mark(session)
        heard = [
            _item(state="undone", notified_utc=DAY_BEFORE, closed_utc=NIGHT + timedelta(hours=h))
            for h in (1, 2)
        ]
        unheard = _item(state="undone", closed_utc=NIGHT + timedelta(hours=1))
        session.add_all([*heard, unheard])
        await session.flush()
        assert (
            await whats_changed.on_moved(session, heard[0], "undone", now=heard[0].closed_utc) == 0
        )

        # One notice says it for both changes he had heard of.
        assert await whats_changed.morning_push(session, now=MORNING) == 1
        assert _bodies(_vapid) == [whats_changed.UNDO_PUSH]


@pytest.mark.asyncio
async def test_a_change_taken_back_out_by_day_is_not_told_twice(
    db_conn: AsyncConnection, _vapid: MagicMock
) -> None:
    async with _factory(db_conn)() as session:
        await _mark(session)
        item = _item(state="undone", notified_utc=DAY_BEFORE, closed_utc=DAY_BEFORE)
        session.add(item)
        await session.flush()
        assert await whats_changed.on_moved(session, item, "undone", now=DAY_BEFORE) == 1
        assert await whats_changed.morning_push(session, now=MORNING) == 0
        assert _bodies(_vapid) == [whats_changed.UNDO_PUSH]


@pytest.mark.asyncio
async def test_his_own_quiet_hours_decide_what_the_morning_retells(
    db_conn: AsyncConnection, _vapid: MagicMock
) -> None:
    async with _factory(db_conn)() as session:
        # His own hours, 01:00 to 05:00: 00:14 is outside them, so it went at once.
        await _mark(session, own=(time(1, 0), time(5, 0)))
        shipped = _item()
        undone = _item(state="undone", notified_utc=DAY_BEFORE, closed_utc=NIGHT)
        session.add_all([shipped, undone])
        await session.flush()
        assert await whats_changed.on_moved(session, shipped, "shipped", now=NIGHT) == 1
        assert await whats_changed.on_moved(session, undone, "undone", now=NIGHT) == 1
        assert await whats_changed.morning_push(session, now=MORNING) == 0
        assert _vapid.call_count == 2


# -- The morning job ------------------------------------------------------------------------------


def test_the_morning_job_is_registered_watched_and_runnable() -> None:
    created = scheduler.create_scheduler()
    try:
        job = created.get_job("whats_changed_morning")
        assert job is not None
        assert str(job.trigger) == "cron[hour='7', minute='15']"
        assert str(job.trigger.timezone) == "Europe/London"
    finally:
        if created.running:
            created.shutdown(wait=False)
    assert run_scheduled.JOBS["whats-changed-morning"] is scheduler.run_whats_changed_morning
    assert job_ledger_freshness.MAX_AGE["whats-changed-morning"] == timedelta(days=2)
    assert "whats-changed-morning" in job_runs._LOCAL_DAILY_JOBS


@pytest.mark.asyncio
async def test_the_morning_job_commits_what_it_told(monkeypatch: pytest.MonkeyPatch) -> None:
    pushed = AsyncMock(return_value=2)
    monkeypatch.setattr(whats_changed, "morning_push", pushed)
    commits: list[bool] = []

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def commit(self) -> None:
            commits.append(True)

    monkeypatch.setattr(scheduler, "AsyncSessionLocal", _Session)
    result = await scheduler.run_whats_changed_morning()
    assert result.status == "succeeded"
    assert dict(result.counters) == {"pushed": 2}
    assert commits == [True]

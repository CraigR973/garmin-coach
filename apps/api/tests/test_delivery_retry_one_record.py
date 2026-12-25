"""When the rail resends a change that failed, one row says it is on Zwift, not two.

The interval editor's save path was fixed on 25 Dec (PR #504): an edit that reached
Zwift through the session's live event stays ``approved`` and names that row. The
recovery path has the same shape. When a change could not reach intervals.icu (an
interval edit while it was down, or a session that could not be built), its row is
kept as ``failed``; the next reconciliation re-syncs the live event in place, and
``mark_retry_delivered`` then marked the failed row ``pushed`` too, with the live row's
event id. Two rows claimed one event.

Batch 335's rule now covers this path as well: the failed row stays ``approved``,
records the live row that delivered it (``deliveredByProposalId``), and is never pushed
again. The live row, carrying what Zwift really has, is the delivery. A failed interval
edit is resent as Mark saved it, as the save path would have sent it, so the live event
carries it under its own origin and a later morning easing leaves it his.

Dates and doses are invented, well away from Mark's plan.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import PlannedWorkout, WorkoutDeliveryProposal
from src.models.profile import Profile
from src.services.executable_coaching import (
    ExecutableCoachingService,
    _proposal_content_matches_workout,
)
from src.services.interval_workout_editor import EditableIntervalBlock, IntervalLeg
from src.services.workout_delivery import (
    DELIVERED_BY_KEY,
    STATUS_APPROVED,
    STATUS_FAILED,
    STATUS_PUSHED,
    delivered_elsewhere,
)
from tests.test_executable_coaching import SWEET_SPOT_STRUCTURED, _FakeIntervalsClient, _seed_bike

EDIT_DAY = date(2026, 3, 17)
BUILD_DAY = date(2026, 3, 19)
EDIT = EditableIntervalBlock(
    repeat=6,
    work=IntervalLeg(duration_sec=140, power_pct=97, cadence_rpm=90),
    rest=IntervalLeg(duration_sec=160, power_pct=51, cadence_rpm=80),
)


async def _rows(session: AsyncSession, user_id: uuid.UUID) -> list[WorkoutDeliveryProposal]:
    return list(
        (
            await session.scalars(
                select(WorkoutDeliveryProposal)
                .where(WorkoutDeliveryProposal.user_id == user_id)
                .order_by(WorkoutDeliveryProposal.created_at)
            )
        ).all()
    )


def _pushed(rows: list[WorkoutDeliveryProposal]) -> list[uuid.UUID]:
    return [row.id for row in rows if row.status == STATUS_PUSHED]


def _assert_resolved_by(row: WorkoutDeliveryProposal, live: WorkoutDeliveryProposal) -> None:
    """The failed row now names the row that delivered it, and claims no push of its own."""

    assert row.status == STATUS_APPROVED
    assert row.pushed_at_utc is None and row.intervals_event_id is None
    assert row.last_error is None
    assert delivered_elsewhere(row)
    assert row.structured_workout_ir[DELIVERED_BY_KEY] == str(live.id)
    assert "deliveryFailure" not in row.structured_workout_ir


@pytest.mark.asyncio
async def test_a_failed_interval_edit_resent_by_the_rail_leaves_one_pushed_row(
    db_conn: AsyncConnection,
) -> None:
    user_id, workout_id = uuid.uuid4(), uuid.uuid4()
    await _seed_bike(db_conn, user_id, workout_id, workout_date=EDIT_DAY)
    fake = _FakeIntervalsClient()

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session, intervals_client=fake)
        await service.reconcile_deliveries(user, start_date=EDIT_DAY, end_date=EDIT_DAY)
        live = await service.rail.latest_delivered_for_workout(user_id, workout_id)
        assert live is not None and live.intervals_event_id == "evt_123"

        fake.fail_update = True
        with pytest.raises(HTTPException, match="intervals.icu update failed"):
            await service.approve_interval_edit(user, planned_workout_id=workout_id, block=EDIT)

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        rows = await _rows(session, user_id)
        assert [row.status for row in rows] == [STATUS_PUSHED, STATUS_FAILED]
        failed_edit = rows[1]
        assert failed_edit.approved_at_utc is not None
        edit_steps = failed_edit.structured_workout_ir["steps"]

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        fake.fail_update = False
        service = ExecutableCoachingService(session, intervals_client=fake)
        delivered = await service.reconcile_deliveries(user, start_date=EDIT_DAY, end_date=EDIT_DAY)

        edited = await session.scalar(
            select(PlannedWorkout).where(
                PlannedWorkout.user_id == user_id, PlannedWorkout.is_active.is_(True)
            )
        )
        assert edited is not None and edited.version == 2

        rows = await _rows(session, user_id)
        # One live event, one row that says it delivered it: the live row, re-synced.
        assert _pushed(rows) == [live.id]
        assert [row.id for row in delivered] == [live.id]
        resent = delivered[0]
        assert resent.intervals_event_id == "evt_123"
        assert (resent.planned_workout_id, resent.planned_workout_version) == (edited.id, 2)
        assert resent.structured_workout_ir["plannedWorkoutVersion"] == 2
        assert resent.last_error is None
        # What went is the edit as he saved it, under its own origin.
        assert resent.structured_workout_ir["origin"] == "interval_editor"
        assert resent.structured_workout_ir["adjustment"]["kind"] == "interval_editor"
        assert resent.structured_workout_ir["steps"] == edit_steps
        assert DELIVERED_BY_KEY not in resent.structured_workout_ir
        # So a morning's easing later finds his edit on Zwift and leaves it.
        eased = dict(resent.structured_workout_ir, origin="amber_regeneration", steps=[])
        assert _proposal_content_matches_workout(resent, edited, eased)

        # The edit's own row is approved, as Mark saved it, and names the live row.
        (edit_row,) = [row for row in rows if row.id == failed_edit.id]
        _assert_resolved_by(edit_row, live)
        assert edit_row.approved_at_utc is not None
        assert edit_row.structured_workout_ir["origin"] == "interval_editor"
        assert not [row for row in rows if row.status == STATUS_FAILED]

        # Zwift saw one update and no second event, and nothing will send it again.
        assert [event_id for event_id, _ in fake.updates] == ["evt_123"]
        assert len(fake.payloads) == 1
        assert await service._approved_unpushed(user_id, EDIT_DAY) == []
        latest = await service.rail.latest_delivered_for_workout(user_id, edited.id)
        assert latest is not None and latest.id == live.id

        assert (
            await service.reconcile_deliveries(user, start_date=EDIT_DAY, end_date=EDIT_DAY) == []
        )
        assert len(fake.payloads) == 1 and len(fake.updates) == 1
        assert _pushed(await _rows(session, user_id)) == [live.id]


@pytest.mark.asyncio
async def test_a_failure_record_resolved_by_the_rail_is_not_a_second_delivery(
    db_conn: AsyncConnection,
) -> None:
    user_id, v1_id, v2_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await _seed_bike(db_conn, user_id, v1_id, workout_date=BUILD_DAY)
    fake = _FakeIntervalsClient()

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session, intervals_client=fake)
        await service.reconcile_deliveries(user, start_date=BUILD_DAY, end_date=BUILD_DAY)
        live = await service.rail.latest_delivered_for_workout(user_id, v1_id)
        assert live is not None

        # The slot is re-versioned with a session that cannot be built yet.
        v1 = await session.get(PlannedWorkout, v1_id)
        assert v1 is not None
        v1.is_active = False
        session.add(
            PlannedWorkout(
                id=v2_id,
                user_id=user_id,
                workout_date=BUILD_DAY,
                version=2,
                title="Sweet Spot Builder",
                workout_type="bike_sweet_spot",
                status="planned",
                is_active=True,
                planned_duration_min=75,
                intensity_target="88-94% FTP",
                structured_workout={},
                source="weekly_restructure",
            )
        )
        await session.commit()
        assert (
            await service.reconcile_deliveries(user, start_date=BUILD_DAY, end_date=BUILD_DAY) == []
        )

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        rows = await _rows(session, user_id)
        assert [row.status for row in rows] == [STATUS_PUSHED, STATUS_FAILED]
        record = rows[1]
        assert record.structured_workout_ir["source"] == "delivery_failure"

        v2 = await session.get(PlannedWorkout, v2_id)
        assert v2 is not None
        v2.structured_workout = SWEET_SPOT_STRUCTURED
        await session.commit()

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session, intervals_client=fake)
        delivered = await service.reconcile_deliveries(
            user, start_date=BUILD_DAY, end_date=BUILD_DAY
        )

        rows = await _rows(session, user_id)
        assert _pushed(rows) == [live.id]
        assert [row.id for row in delivered] == [live.id]
        assert (delivered[0].planned_workout_id, delivered[0].planned_workout_version) == (
            v2_id,
            2,
        )
        (record_row,) = [row for row in rows if row.id == record.id]
        _assert_resolved_by(record_row, live)
        assert record_row.structured_workout_ir["source"] == "delivery_failure"
        assert not [row for row in rows if row.status == STATUS_FAILED]
        assert [event_id for event_id, _ in fake.updates] == ["evt_123"]
        assert len(fake.payloads) == 1

"""An interval edit on a session already on Zwift leaves one pushed row, not two.

Seen in production: saving an edit in the interval editor re-synced the session's live
event in place (the live row took the edit and was marked pushed again) and then marked
the edit's own proposal ``pushed`` too, with the same event id, milliseconds later.
Batch 335's rule covers this case: a change that reached Zwift through another row's
live event stays ``approved``, records that row (``deliveredByProposalId``), and is
never pushed again. Approve & upload already followed it; the interval editor did not.

Dates and doses are invented, well away from Mark's plan.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import PlannedWorkout, WorkoutDeliveryProposal
from src.models.profile import Profile
from src.services.executable_coaching import ExecutableCoachingService
from src.services.interval_workout_editor import EditableIntervalBlock, IntervalLeg
from src.services.workout_delivery import (
    DELIVERED_BY_KEY,
    STATUS_APPROVED,
    STATUS_PUSHED,
    delivered_elsewhere,
)
from tests.test_executable_coaching import _FakeIntervalsClient, _seed_bike

DAY = date(2026, 2, 10)
EDIT = EditableIntervalBlock(
    repeat=7,
    work=IntervalLeg(duration_sec=130, power_pct=93, cadence_rpm=88),
    rest=IntervalLeg(duration_sec=170, power_pct=47, cadence_rpm=77),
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


@pytest.mark.asyncio
async def test_an_interval_edit_on_a_live_event_leaves_one_pushed_row(
    db_conn: AsyncConnection,
) -> None:
    user_id, workout_id = uuid.uuid4(), uuid.uuid4()
    await _seed_bike(db_conn, user_id, workout_id, workout_date=DAY)
    fake = _FakeIntervalsClient()

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session, intervals_client=fake)
        await service.reconcile_deliveries(user, start_date=DAY, end_date=DAY)
        live = await service.rail.latest_delivered_for_workout(user_id, workout_id)
        assert live is not None and live.intervals_event_id == "evt_123"

        delivered = await service.approve_interval_edit(
            user, planned_workout_id=workout_id, block=EDIT
        )

        edited = await session.scalar(
            select(PlannedWorkout).where(
                PlannedWorkout.user_id == user_id, PlannedWorkout.is_active.is_(True)
            )
        )
        assert edited is not None and edited.version == 2

        rows = await _rows(session, user_id)
        pushed = [row for row in rows if row.status == STATUS_PUSHED]
        # One live event, one row that says it delivered it: the live row, carrying the edit.
        assert [row.id for row in pushed] == [live.id]
        assert delivered.id == live.id
        assert delivered.intervals_event_id == "evt_123"
        assert delivered.structured_workout_ir["origin"] == "interval_editor"
        assert (delivered.planned_workout_id, delivered.planned_workout_version) == (
            edited.id,
            2,
        )

        # The edit's own proposal is approved and names the row that delivered it.
        (edit,) = [row for row in rows if row.id != live.id]
        assert edit.status == STATUS_APPROVED
        assert edit.approved_at_utc is not None
        assert edit.pushed_at_utc is None and edit.intervals_event_id is None
        assert delivered_elsewhere(edit)
        assert edit.structured_workout_ir[DELIVERED_BY_KEY] == str(live.id)

        # Zwift saw one update and no second event, and nothing will send it again.
        assert [event_id for event_id, _ in fake.updates] == ["evt_123"]
        assert len(fake.payloads) == 1
        assert await service._approved_unpushed(user_id, DAY) == []
        latest = await service.rail.latest_delivered_for_workout(user_id, edited.id)
        assert latest is not None and latest.id == live.id

        await service.reconcile_deliveries(user, start_date=DAY, end_date=DAY)
        assert len(fake.payloads) == 1
        assert [row.id for row in await _rows(session, user_id) if row.status == STATUS_PUSHED] == [
            live.id
        ]


@pytest.mark.asyncio
async def test_an_interval_edit_with_no_live_event_pushes_its_own_row_once(
    db_conn: AsyncConnection,
) -> None:
    user_id, workout_id = uuid.uuid4(), uuid.uuid4()
    await _seed_bike(db_conn, user_id, workout_id, workout_date=DAY)
    fake = _FakeIntervalsClient()

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session, intervals_client=fake)

        delivered = await service.approve_interval_edit(
            user, planned_workout_id=workout_id, block=EDIT
        )

        rows = await _rows(session, user_id)
        assert [(row.id, row.status) for row in rows] == [(delivered.id, STATUS_PUSHED)]
        assert delivered.intervals_event_id == "evt_123"
        assert not delivered_elsewhere(delivered)
        assert len(fake.payloads) == 1 and fake.updates == []

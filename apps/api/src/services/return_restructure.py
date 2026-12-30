"""The rows behind "pick up where you left off", and the one tap that applies it (Batch 408).

The rules are pure (``return_after_break``); this loads the block and its key sessions, and
owns the three things Mark can do with the offer:

* **see it** (:meth:`ReturnRestructureService.offer`): shown while there is a break and a
  build week is still to come, unless a holiday is running, today's morning carries a
  symptom floor, or he said "Not now" to this break;
* **apply it** (:meth:`ReturnRestructureService.apply`): each changed key session is
  versioned (the old row deactivated, the new one ``source='return_restructure'``), the
  change is audited in ``analyses``, and the changed rides are re-synced to Zwift in place
  (push-on-plan-set, Decision #99). His tap is the approval, as it is for the interval
  editor. An apply makes only the changes he saw: the offer's fingerprint must still match;
* **say "Not now"** (:meth:`ReturnRestructureService.dismiss`): recorded in ``analyses``
  against the break (its last completed build week), so the card stays away until a new
  break; the floor still applies.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import (
    Activity,
    Analysis,
    PlanBlock,
    PlannedWorkout,
    WorkoutDeliveryProposal,
)
from src.models.profile import Profile
from src.services.daily_loop import ANALYSIS_TYPE_MORNING
from src.services.holiday_pause import HolidayPauseService
from src.services.long_rides import RECENT_RIDE_DAYS, longest_ridden
from src.services.return_after_break import (
    COMPLETED,
    KEY_KINDS,
    PLAN_SOURCES,
    RETURN_SOURCE,
    Dose,
    FloorRepeat,
    Offer,
    Session,
    StepCap,
    Week,
    current_block,
    floor_repeats,
    return_offer,
    ridden_dose,
    step_caps,
)
from src.services.workout_categories import is_bike_workout_type
from src.services.workout_delivery import STATUS_PUSHED, is_ride

AUDIT_TYPE_APPLIED: Final = "return_restructure"
AUDIT_TYPE_DISMISSED: Final = "return_offer_dismissed"
AUDIT_PROMPT_VERSION: Final = "return-restructure:v1"


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _session(row: PlannedWorkout) -> Session:
    return Session(
        id=str(row.id),
        workout_date=row.workout_date,
        workout_type=row.workout_type,
        status=row.status,
        title=row.title,
        structured=row.structured_workout if isinstance(row.structured_workout, Mapping) else {},
        intensity_target=row.intensity_target,
        source=row.source,
        planned_duration_min=row.planned_duration_min,
    )


async def load_plan(
    db: AsyncSession, user_id: uuid.UUID, today: date
) -> tuple[list[Week], list[Session]]:
    """The block running today, and its active key sessions."""

    blocks = (await db.execute(select(PlanBlock).where(PlanBlock.user_id == user_id))).scalars()
    latest: dict[str, PlanBlock] = {}
    for block in blocks:
        held = latest.get(block.name)
        if held is None or block.version > held.version:
            latest[block.name] = block
    weeks = list(
        current_block(
            (
                Week(
                    start=block.start_date,
                    end=block.end_date,
                    block_type=block.block_type,
                    sequence_index=block.sequence_index,
                    name=block.name,
                )
                for block in latest.values()
            ),
            today,
        )
    )
    if not weeks:
        return [], []
    rows = (
        (
            await db.execute(
                select(PlannedWorkout).where(
                    PlannedWorkout.user_id == user_id,
                    PlannedWorkout.is_active.is_(True),
                    PlannedWorkout.workout_type.in_(tuple(KEY_KINDS)),
                    PlannedWorkout.workout_date >= weeks[0].start,
                    PlannedWorkout.workout_date <= weeks[-1].end,
                )
            )
        )
        .scalars()
        .all()
    )
    return weeks, [_session(row) for row in rows]


async def load_floor_repeats(
    db: AsyncSession, user_id: uuid.UUID, today: date
) -> list[FloorRepeat]:
    """Today's key sessions that repeat his last completed one (``floor_repeats``)."""

    weeks, sessions = await load_plan(db, user_id, today)
    return floor_repeats(weeks, sessions, today) if weeks else []


async def load_plan_own(db: AsyncSession, user_id: uuid.UUID, weeks: list[Week]) -> list[Session]:
    """The block's progression (Batch 409): the plan's own key sessions as the block was
    written, active or not, the latest version of each where the plan was written again."""

    if not weeks:
        return []
    rows = (
        await db.execute(
            select(PlannedWorkout).where(
                PlannedWorkout.user_id == user_id,
                PlannedWorkout.source.in_(tuple(PLAN_SOURCES)),
                PlannedWorkout.workout_type.in_(tuple(KEY_KINDS)),
                PlannedWorkout.workout_date >= weeks[0].start,
                PlannedWorkout.workout_date <= weeks[-1].end,
            )
        )
    ).scalars()
    latest: dict[tuple[date, str], PlannedWorkout] = {}
    for row in rows:
        key = (row.workout_date, row.workout_type)
        held = latest.get(key)
        if held is None or row.version > held.version:
            latest[key] = row
    return [_session(row) for row in latest.values()]


async def load_ridden(
    db: AsyncSession, user_id: uuid.UUID, sessions: list[Session]
) -> dict[str, Dose | None]:
    """What he rode of each completed key session that was delivered (Batch 409): the
    newest pushed ride for its row, a morning's easing taken back off (``ridden_dose``)."""

    completed = {s.id: s for s in sessions if s.status == COMPLETED}
    if not completed:
        return {}
    proposals = (
        await db.execute(
            select(WorkoutDeliveryProposal)
            .where(
                WorkoutDeliveryProposal.user_id == user_id,
                WorkoutDeliveryProposal.status == STATUS_PUSHED,
                WorkoutDeliveryProposal.planned_workout_id.in_(
                    [uuid.UUID(sid) for sid in completed]
                ),
            )
            .order_by(WorkoutDeliveryProposal.created_at)
        )
    ).scalars()
    delivered: dict[str, Mapping[str, Any]] = {}
    for proposal in proposals:
        ir = proposal.structured_workout_ir
        if isinstance(ir, Mapping):
            delivered[str(proposal.planned_workout_id)] = ir  # the newest wins
    carried: set[uuid.UUID] = set()
    for ride in delivered.values():
        adjustment = ride.get("adjustment")
        for key in ("stepOf", "repeatOf"):
            item = adjustment.get(key) if isinstance(adjustment, Mapping) else None
            source_id = item.get("plannedWorkoutId") if isinstance(item, Mapping) else None
            try:
                carried.add(uuid.UUID(str(source_id)))
            except ValueError:
                continue
    sources: dict[str, Session] = {}
    if carried:
        rows = (
            await db.execute(
                select(PlannedWorkout).where(
                    PlannedWorkout.user_id == user_id, PlannedWorkout.id.in_(carried)
                )
            )
        ).scalars()
        sources = {str(row.id): _session(row) for row in rows}
    return {
        sid: ridden_dose(completed[sid], ir, sources)
        for sid, ir in delivered.items()
        if sid in completed
    }


async def load_step_caps(db: AsyncSession, user_id: uuid.UUID, today: date) -> list[StepCap]:
    """Today's key sessions capped one step up from his last one (``step_caps``)."""

    weeks, sessions = await load_plan(db, user_id, today)
    if not weeks:
        return []
    plan = await load_plan_own(db, user_id, weeks)
    ridden = await load_ridden(db, user_id, sessions)
    return step_caps(weeks, sessions, plan, today, ridden)


async def load_longest_ride(db: AsyncSession, user_id: uuid.UUID, today: date) -> int | None:
    """The longest ride he actually rode in the four weeks before ``today``, in minutes to the
    nearest five (Batch 420); 0 when he rode nothing. ``None`` when no ride is recorded but
    one is ticked off: the recording is missing, so nothing can be said."""

    first = today - timedelta(days=RECENT_RIDE_DAYS)
    rides = (
        await db.execute(
            select(Activity.activity_type, Activity.activity_name, Activity.duration_sec).where(
                Activity.user_id == user_id,
                Activity.start_utc >= datetime(first.year, first.month, first.day),
                Activity.start_utc < datetime(today.year, today.month, today.day),
            )
        )
    ).all()
    longest = longest_ridden(
        ride.duration_sec for ride in rides if is_ride(ride.activity_type, ride.activity_name)
    )
    if longest > 0:
        return longest
    ticked = (
        await db.execute(
            select(PlannedWorkout.workout_type).where(
                PlannedWorkout.user_id == user_id,
                PlannedWorkout.is_active.is_(True),
                PlannedWorkout.status == COMPLETED,
                PlannedWorkout.workout_date >= first,
                PlannedWorkout.workout_date < today,
            )
        )
    ).scalars()
    return None if any(is_bike_workout_type(kind) for kind in ticked) else 0


def _graded_floor(packet: Any) -> Any:
    verdict = packet.get("verdict") if isinstance(packet, Mapping) else None
    graded = verdict.get("graded") if isinstance(verdict, Mapping) else None
    return graded.get("floor") if isinstance(graded, Mapping) else None


@dataclass(frozen=True, slots=True)
class ApplyResult:
    offer: Offer
    versioned: list[PlannedWorkout]
    deliveries: int


class ReturnRestructureService:
    def __init__(self, db: AsyncSession, *, intervals_client: Any = None) -> None:
        self.db = db
        self.intervals_client = intervals_client

    async def _dismissed(self, user_id: uuid.UUID, last_hard_week: date) -> bool:
        rows = (
            await self.db.execute(
                select(Analysis.context_packet).where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == AUDIT_TYPE_DISMISSED,
                )
            )
        ).scalars()
        return any(
            isinstance(packet, Mapping)
            and packet.get("lastHardWeekStart") == last_hard_week.isoformat()
            for packet in rows
        )

    async def _symptom_floor_today(self, user_id: uuid.UUID, today: date) -> bool:
        packet = await self.db.scalar(
            select(Analysis.context_packet)
            .where(
                Analysis.user_id == user_id,
                Analysis.analysis_type == ANALYSIS_TYPE_MORNING,
                Analysis.subject_date == today,
            )
            .order_by(Analysis.generated_at_utc.desc(), Analysis.created_at.desc())
            .limit(1)
        )
        return _graded_floor(packet) is not None

    async def offer(self, player: Profile, today: date) -> Offer | None:
        """The offer Home shows today, or ``None`` (module docstring)."""

        weeks, sessions = await load_plan(self.db, player.id, today)
        offer = return_offer(weeks, sessions, today) if weeks else None
        if offer is None:
            return None
        if await HolidayPauseService(self.db).get_active_window(player, today=today):
            return None
        if await self._symptom_floor_today(player.id, today):
            return None
        if await self._dismissed(player.id, offer.last_done.start):
            return None
        return offer

    async def dismiss(self, player: Profile, today: date, last_hard_week: date) -> None:
        """He said "Not now" to the break that follows ``last_hard_week``."""

        if await self._dismissed(player.id, last_hard_week):
            return
        self.db.add(
            Analysis(
                user_id=player.id,
                activity_id=None,
                analysis_type=AUDIT_TYPE_DISMISSED,
                subject_date=today,
                generated_at_utc=_utcnow(),
                prompt_version=AUDIT_PROMPT_VERSION,
                model_name=None,
                verdict=None,
                context_packet={"lastHardWeekStart": last_hard_week.isoformat()},
                output_markdown="Not now: the return offer was put aside.",
                raw_response={},
            )
        )
        await self.db.commit()

    async def apply(
        self, player: Profile, today: date, fingerprint: str, *, deliver: bool = True
    ) -> ApplyResult:
        """Make the changes he saw (module docstring). 409 if the offer has changed."""

        offer = await self.offer(player, today)
        if offer is None or offer.fingerprint != fingerprint:
            raise HTTPException(
                status_code=409, detail="The plan has changed since you looked. Look again."
            )
        rows = {
            str(row.id): row
            for row in (
                await self.db.execute(
                    select(PlannedWorkout).where(
                        PlannedWorkout.user_id == player.id,
                        PlannedWorkout.id.in_(
                            [
                                uuid.UUID(sid)
                                for change in offer.changes
                                for sid in (
                                    change.target.id,
                                    change.source.id if change.source else None,
                                )
                                if sid is not None
                            ]
                        ),
                    )
                )
            ).scalars()
        }
        versioned: list[PlannedWorkout] = []
        for change in offer.changes:
            if change.source is None:
                continue
            versioned.append(
                await self._version(player, rows[change.target.id], rows[change.source.id])
            )
        self.db.add(
            Analysis(
                user_id=player.id,
                activity_id=None,
                analysis_type=AUDIT_TYPE_APPLIED,
                subject_date=today,
                generated_at_utc=_utcnow(),
                prompt_version=AUDIT_PROMPT_VERSION,
                model_name=None,
                verdict=None,
                context_packet={
                    **offer.to_packet(),
                    "versioned": [
                        {"id": str(row.id), "workoutDate": row.workout_date.isoformat()}
                        for row in versioned
                    ],
                },
                output_markdown="\n".join(change.line for change in offer.changes),
                raw_response={},
            )
        )
        await self.db.commit()
        deliveries = 0
        if deliver and versioned:
            # Push-on-plan-set (Decision #99): the changed rides are re-synced in place.
            from src.services.executable_coaching import ExecutableCoachingService

            delivery = ExecutableCoachingService(self.db, intervals_client=self.intervals_client)
            dates = [row.workout_date for row in versioned]
            deliveries = len(
                await delivery.reconcile_deliveries(
                    player, start_date=min(dates), end_date=max(dates)
                )
            )
        return ApplyResult(offer=offer, versioned=versioned, deliveries=deliveries)

    async def _version(
        self, player: Profile, target: PlannedWorkout, source: PlannedWorkout
    ) -> PlannedWorkout:
        highest = await self.db.scalar(
            select(func.max(PlannedWorkout.version)).where(
                PlannedWorkout.user_id == player.id,
                PlannedWorkout.workout_date == target.workout_date,
            )
        )
        # Only the key session is replaced: a strength row on the same day stays active.
        await self.db.execute(
            update(PlannedWorkout)
            .where(PlannedWorkout.user_id == player.id, PlannedWorkout.id == target.id)
            .values(is_active=False)
        )
        row = PlannedWorkout(
            user_id=player.id,
            plan_block_id=target.plan_block_id,
            workout_date=target.workout_date,
            version=(highest or 0) + 1,
            title=source.title,
            workout_type=source.workout_type,
            status="planned",
            is_active=True,
            planned_duration_min=source.planned_duration_min,
            intensity_target=source.intensity_target,
            structured_workout=dict(source.structured_workout or {}),
            source=RETURN_SOURCE,
        )
        self.db.add(row)
        await self.db.flush()
        return row

from __future__ import annotations

import html
import json
import re
import uuid
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol, TypedDict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.coaching import (
    Activity,
    Analysis,
    KnowledgeBase,
    PlannedWorkout,
    WorkoutDeliveryProposal,
)
from src.models.profile import Profile
from src.services.bulk_history_reads import without_activity_raw_summary
from src.services.verdict_scaling import _normalize_verdict, blocks_red_vo2
from src.services.workout_categories import is_bike_workout_type

DEFAULT_FTP_WATTS = 280
INTERVAL_BLOCK_MIN_REPEATS = 1
INTERVAL_BLOCK_MAX_REPEATS = 20
# Batch 263: active neuromuscular plan steps are 12 seconds at 185% FTP.
# These source-grammar bounds are shared by expansion and the editor mapper so a
# value the editor accepts can never become undeliverable one function later.
INTERVAL_BLOCK_MIN_WORK_DURATION_SEC = 10
INTERVAL_BLOCK_MAX_WORK_DURATION_SEC = 7200
INTERVAL_BLOCK_MIN_REST_DURATION_SEC = 0
INTERVAL_BLOCK_MAX_REST_DURATION_SEC = 3600
INTERVAL_BLOCK_MIN_POWER_PCT = 40
INTERVAL_BLOCK_MAX_POWER_PCT = 200
INTERVAL_BLOCK_MIN_CADENCE_RPM = 40
INTERVAL_BLOCK_MAX_CADENCE_RPM = 130
PROVIDER_INTERVALS_ICU = "intervals_icu"
STATUS_PROPOSED = "proposed"
STATUS_APPROVED = "approved"
STATUS_PUSHED = "pushed"
STATUS_FAILED = "failed"
STATUS_DELETED = "deleted"
# Batch 249.4 (CI239-12 / CI211-01): a proposal for a day that has been and gone
# was never approved and never will be. Seventeen of them had accumulated in
# production by 2026-09-03, the oldest from 2026-06-27, and nothing in the app
# had a word for that state — so "offered and never taken" was indistinguishable
# from "waiting for Mark" in every query anybody would write.
STATUS_EXPIRED = "expired"

# A workout date is local and the job runs in UTC, so a strictly-past comparison
# could expire "today" for a user a few hours behind. One day of slack costs
# nothing: a proposal for yesterday is just as dead tomorrow.
PROPOSAL_EXPIRY_GRACE_DAYS = 1
# Batch 335: an approved change that reached Zwift by updating another row's live event
# (Approve & upload replaces the event already on the date) records that row here. It
# stays ``approved`` rather than claiming a push of its own, and is never pushed again.
DELIVERED_BY_KEY = "deliveredByProposalId"
PostActivityKind = Literal["ride", "strength", "flexibility", "walk"]
DeliveryFailureCode = Literal[
    "intervals_create_failed",
    "intervals_update_failed",
    "intervals_delete_failed",
    "missing_ftp",
    "malformed_workout",
]


def delivered_elsewhere(proposal: WorkoutDeliveryProposal) -> bool:
    """True for an approved change another row's live event already delivered (Batch 335)."""
    ir = proposal.structured_workout_ir
    return isinstance(ir, dict) and bool(ir.get(DELIVERED_BY_KEY))


def retained_change_ir(failed: WorkoutDeliveryProposal | None) -> dict[str, Any] | None:
    """The ride a change kept as failed still means to send, or None for a failure record.

    An interval edit saved while intervals.icu was down keeps its own IR, made as Mark
    saved it: the retry sends that, as the save path would have, so the live event
    carries his edit under its own origin and stays his. A record of a session that
    could not be built (``source`` ``delivery_failure``) has no ride of its own.
    """

    if failed is None or not isinstance(failed.structured_workout_ir, dict):
        return None
    ir = deepcopy(failed.structured_workout_ir)
    if ir.get("source") == "delivery_failure" or not ir.get("steps"):
        return None
    ir.pop("deliveryFailure", None)
    ir.pop(DELIVERED_BY_KEY, None)
    return ir


class DeliveryFailure(TypedDict):
    code: DeliveryFailureCode
    stage: str
    retryable: bool
    detail: str
    userId: str
    plannedWorkoutId: str | None
    plannedWorkoutVersion: int


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _delivery_failure(
    *,
    code: DeliveryFailureCode,
    stage: str,
    retryable: bool,
    detail: object,
    user_id: uuid.UUID,
    planned_workout_id: uuid.UUID | None,
    planned_workout_version: int,
) -> DeliveryFailure:
    return {
        "code": code,
        "stage": stage,
        "retryable": retryable,
        "detail": str(detail),
        "userId": str(user_id),
        "plannedWorkoutId": (str(planned_workout_id) if planned_workout_id is not None else None),
        "plannedWorkoutVersion": planned_workout_version,
    }


def _failure_json(failure: DeliveryFailure) -> str:
    return json.dumps(failure, sort_keys=True, separators=(",", ":"))


def _http_failure_is_retryable(exc: HTTPException) -> bool:
    return exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS or exc.status_code >= 500


def _ir_workout_context(
    proposal: WorkoutDeliveryProposal,
    ir: dict[str, Any],
) -> tuple[uuid.UUID | None, int]:
    planned_workout_id = proposal.planned_workout_id
    raw_workout_id = ir.get("plannedWorkoutId")
    if raw_workout_id is not None:
        try:
            planned_workout_id = uuid.UUID(str(raw_workout_id))
        except ValueError:
            pass
    planned_workout_version = proposal.planned_workout_version
    raw_version = ir.get("plannedWorkoutVersion")
    if isinstance(raw_version, int):
        planned_workout_version = raw_version
    return planned_workout_id, planned_workout_version


@dataclass(frozen=True)
class IntervalsCreateResult:
    event_id: str
    raw_response: dict[str, Any]


@dataclass(frozen=True)
class WeekAheadEntry:
    workout: PlannedWorkout
    proposal: WorkoutDeliveryProposal | None


@dataclass(frozen=True)
class PlanActivity:
    activity: Activity
    activity_kind: PostActivityKind


@dataclass(frozen=True)
class WeekAheadDayActivities:
    date: date
    activities: list[PlanActivity]


def _planned_workout_activity_kind(workout: PlannedWorkout) -> PostActivityKind | None:
    workout_type = workout.workout_type
    if workout_type.startswith("bike_"):
        return "ride"
    if workout_type.startswith("strength_"):
        return "strength"
    if workout_type == "mobility":
        return "flexibility"
    if workout_type in {"walk", "walking", "walk_recovery"} or workout_type.startswith("walk_"):
        return "walk"
    return None


def _is_flexibility_activity(activity: Activity) -> bool:
    name = (activity.activity_name or "").lower()
    activity_type = (activity.activity_type or "").lower()
    if activity_type == "yoga":
        return False
    return "mobility" in name


def _is_strength_activity(activity: Activity) -> bool:
    return bool(activity.exclude_from_recovery)


def _is_deliberate_walk(activity: Activity) -> bool:
    return (activity.activity_type or "").lower() == "walking" and (
        (activity.duration_sec or 0) >= 30 * 60 or (activity.distance_m or 0) >= 3_000
    )


def _is_ride_activity(activity: Activity) -> bool:
    return is_ride(activity.activity_type, activity.activity_name)


def is_ride(activity_type: str | None, activity_name: str | None) -> bool:
    """Is a recorded activity a bike ride, by Garmin's type and its name?"""

    activity_type = (activity_type or "").lower()
    activity_name = (activity_name or "").lower()
    if activity_type == "virtual_ride" or activity_type.endswith("_ride"):
        return True
    return any(
        token in activity_type or token in activity_name for token in ("cycling", "bike", "biking")
    )


def _post_activity_kind(activity: Activity) -> PostActivityKind | None:
    if _is_flexibility_activity(activity):
        return "flexibility"
    if _is_strength_activity(activity):
        return "strength"
    if _is_deliberate_walk(activity):
        return "walk"
    if _is_ride_activity(activity):
        return "ride"
    return None


class IntervalsEventClient(Protocol):
    async def create_workout_event(self, payload: dict[str, Any]) -> IntervalsCreateResult: ...
    async def update_workout_event(
        self, event_id: str, payload: dict[str, Any]
    ) -> IntervalsCreateResult: ...
    async def delete_workout_event(self, event_id: str) -> None: ...


class IntervalsIcuClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        athlete_id: str | None = None,
        base_url: str | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.intervals_api_key
        self.athlete_id = athlete_id if athlete_id is not None else settings.intervals_athlete_id
        self.base_url = (base_url if base_url is not None else settings.intervals_base_url).rstrip(
            "/"
        )

    def _auth(self) -> tuple[str, str]:
        if not self.api_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="intervals.icu API key is not configured",
            )
        if not self.athlete_id:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="intervals.icu athlete id is not configured",
            )
        return ("API_KEY", self.api_key)

    def _events_url(self, event_id: str | None = None) -> str:
        base = f"{self.base_url}/athlete/{self.athlete_id}/events"
        return f"{base}/{event_id}" if event_id else base

    async def create_workout_event(self, payload: dict[str, Any]) -> IntervalsCreateResult:
        auth = self._auth()
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(self._events_url(), auth=auth, json=payload)
        if response.status_code not in (200, 201):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"intervals.icu event create failed with HTTP {response.status_code}",
            )
        return self._result(response.json())

    async def update_workout_event(
        self, event_id: str, payload: dict[str, Any]
    ) -> IntervalsCreateResult:
        """Update an existing calendar event in place (replace/move).

        Batch 29 re-syncs an already-delivered workout — a manual edit, an
        approved sleep adjustment, or a day swap — by PUTting the new payload to
        ``/events/{event_id}`` rather than creating a duplicate, so the live Zwift
        event keeps its identity (Decision #99, true update-in-place mechanism).
        """
        auth = self._auth()
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.put(self._events_url(event_id), auth=auth, json=payload)
        if response.status_code not in (200, 201):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"intervals.icu event update failed with HTTP {response.status_code}",
            )
        return self._result(response.json(), fallback_event_id=event_id)

    async def delete_workout_event(self, event_id: str) -> None:
        """Delete a calendar event (Skip). A 404 is treated as already-gone so the
        delete is idempotent across retries."""
        auth = self._auth()
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.delete(self._events_url(event_id), auth=auth)
        if response.status_code not in (200, 204, 404):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"intervals.icu event delete failed with HTTP {response.status_code}",
            )

    async def get_athlete(self) -> dict[str, Any]:
        """The athlete record: whether intervals.icu has paused the account (Batch 326).

        intervals.icu pauses a free account 90 days after its last website login, and
        this key's calls do not count as one, so a paused account still accepts every
        event this client writes while sending none of them to Zwift.
        """
        return await self._get_object(f"{self.base_url}/athlete/{self.athlete_id}")

    async def get_connections(self) -> dict[str, Any]:
        """Which services the account is linked to, Zwift among them (Batch 326)."""
        return await self._get_object(f"{self.base_url}/athlete/{self.athlete_id}/connections")

    async def _get_object(self, url: str) -> dict[str, Any]:
        auth = self._auth()
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(url, auth=auth)
        if response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"intervals.icu read failed with HTTP {response.status_code}",
            )
        body = response.json()
        if not isinstance(body, dict):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="intervals.icu read did not return an object",
            )
        return body

    @staticmethod
    def _result(
        body: dict[str, Any], *, fallback_event_id: str | None = None
    ) -> IntervalsCreateResult:
        event_id = str(body.get("id") or fallback_event_id or "")
        if not event_id:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="intervals.icu response did not include an event id",
            )
        return IntervalsCreateResult(event_id=event_id, raw_response=body)


def expand_structured_steps(
    structured: dict[str, Any] | None,
    intensity_target: str | None,
) -> list[dict[str, Any]]:
    """Expand a ``structured_workout`` dict into concrete IR steps (pure, DB-free).

    Shared by ``build_structured_workout_ir`` (the delivery path) and
    ``validate_deliverable_bike_workout`` (the import gate). Raises 422 when the
    workout is not a bike, has no steps, or a step can't resolve — no step is ever
    silently dropped or defaulted to a plausible-looking easy ride.
    """
    structured = structured or {}
    if structured.get("format") != "bike":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only bike workouts can be delivered to Zwift",
        )

    raw_steps = structured.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Structured bike workout has no steps to deliver",
        )

    steps: list[dict[str, Any]] = []
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict):
            continue
        steps.extend(_expand_step(raw_step, intensity_target))

    if not steps:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Structured bike workout did not produce deliverable steps",
        )
    return steps


def validate_deliverable_bike_workout(
    structured: dict[str, Any] | None,
    intensity_target: str | None,
    *,
    context: str = "",
) -> list[dict[str, Any]]:
    """Assert a plan's bike workout is a real, deliverable structured session.

    Import-time gate (Batch 67): every target must resolve (no silent 55% ride),
    the workout must be multi-step, and it must carry a warm-up, a cool-down, and
    at least one authored ramp. Raises ``ValueError`` (with ``context``) so a
    malformed plan fails at import — before anything reaches Zwift. Returns the
    expanded steps so the caller can also check ``duration_min`` traces the sum.
    """
    where = f" ({context})" if context else ""
    try:
        steps = expand_structured_steps(structured, intensity_target)
    except HTTPException as exc:
        raise ValueError(f"bike workout is not deliverable{where}: {exc.detail}") from exc
    if len(steps) < 2:
        raise ValueError(f"bike workout collapsed to a single block{where}")
    phases = {str(step["phase"]) for step in steps}
    if "warmup" not in phases:
        raise ValueError(f"bike workout has no warm-up step{where}")
    if "cooldown" not in phases:
        raise ValueError(f"bike workout has no cool-down step{where}")
    if not any(step["kind"] == "ramp" for step in steps):
        raise ValueError(f"bike workout has no ramp (warm-up/cool-down authored flat){where}")
    return steps


def build_structured_workout_ir(
    workout: PlannedWorkout,
    *,
    ftp_watts: int = DEFAULT_FTP_WATTS,
) -> dict[str, Any]:
    steps = expand_structured_steps(workout.structured_workout, workout.intensity_target)
    total_seconds = sum(int(step["durationSec"]) for step in steps)
    return {
        "version": 1,
        "source": "planned_workouts",
        "plannedWorkoutId": str(workout.id),
        "plannedWorkoutVersion": workout.version,
        "workoutDate": workout.workout_date.isoformat(),
        "name": workout.title,
        "workoutType": workout.workout_type,
        "ftpWatts": ftp_watts,
        "totalDurationSec": total_seconds,
        "cadenceCriticalExpanded": True,
        "steps": steps,
    }


def build_intervals_payload(ir: dict[str, Any]) -> dict[str, Any]:
    return {
        "category": "WORKOUT",
        "start_date_local": f"{ir['workoutDate']}T00:00:00",
        "type": "Ride",
        "name": ir["name"],
        "description": _intervals_description(ir),
    }


def build_zwo_xml(ir: dict[str, Any]) -> str:
    lines = [
        "<workout_file>",
        "  <author>CheckMark</author>",
        f"  <name>{html.escape(str(ir['name']))}</name>",
        "  <sportType>bike</sportType>",
        "  <workout>",
    ]
    for step in ir["steps"]:
        duration = int(step["durationSec"])
        cadence = step.get("cadenceRpm")
        cadence_attr = f' Cadence="{int(cadence)}"' if cadence else ""
        low = float(step["powerStartPct"]) / 100
        high = float(step["powerEndPct"]) / 100
        if step["kind"] == "ramp":
            tag = "Warmup" if step["phase"] == "warmup" else "Cooldown"
            lines.append(
                f'    <{tag} Duration="{duration}" PowerLow="{_zwo_power(low)}" '
                f'PowerHigh="{_zwo_power(high)}"{cadence_attr}/>'
            )
        else:
            lines.append(
                f'    <SteadyState Duration="{duration}" Power="{_zwo_power(high)}"{cadence_attr}/>'
            )
    lines.extend(["  </workout>", "</workout_file>"])
    return "\n".join(lines) + "\n"


class WorkoutDeliveryService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        intervals_client: IntervalsEventClient | None = None,
    ) -> None:
        self.session = session
        self.intervals_client = intervals_client or IntervalsIcuClient()

    async def _morning_verdict_for(self, user_id: uuid.UUID, subject_date: date) -> str | None:
        """Latest stored morning verdict for a rail write, normalised or absent."""
        analysis = await self.session.scalar(
            select(Analysis)
            .where(
                Analysis.user_id == user_id,
                Analysis.analysis_type == "morning",
                Analysis.subject_date == subject_date,
            )
            .order_by(Analysis.generated_at_utc.desc(), Analysis.created_at.desc())
            .limit(1)
        )
        return _normalize_verdict(analysis.verdict) if analysis else None

    async def _day_is_over(self, user_id: uuid.UUID, subject_date: date) -> bool:
        """Has ``subject_date`` already finished in the user's own timezone?

        Batch 277: the Red-never-VO2 guarantee exists to stop a hard session
        being *delivered for someone to ride*. A day that is over cannot be
        ridden, so re-slotting it is bookkeeping, and refusing that only stops
        the record matching what actually happened. This module already holds the
        principle one method below — "an approved, pushed, failed or deleted
        proposal is a record of something that happened and is never rewritten".

        Mark once rode a session the app would not deliver, and the
        correction to his plan could not be made afterwards because this gate
        refused the past date as if it were a future one.
        """
        timezone_name = await self.session.scalar(
            select(Profile.timezone).where(Profile.id == user_id)
        )
        try:
            timezone = ZoneInfo(str(timezone_name or "UTC"))
        except ZoneInfoNotFoundError:
            timezone = ZoneInfo("UTC")
        return subject_date < datetime.now(timezone).date()

    async def _assert_safe_for_rail(
        self,
        *,
        user_id: uuid.UUID,
        subject_date: date,
        ir: dict[str, Any],
    ) -> str | None:
        """Put Red-never-VO2 at the final Zwift boundary (Batch 243).

        Batch 277: the gate applies to a day that can still be ridden. A past
        date is a record, not a delivery — see :meth:`_day_is_over`.
        """
        verdict = await self._morning_verdict_for(user_id, subject_date)
        if await self._day_is_over(user_id, subject_date):
            return verdict
        if blocks_red_vo2(verdict, ir):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A still-recovering day blocks VO2 delivery to Zwift",
            )
        return verdict

    async def expire_stale_proposals(
        self,
        *,
        as_of: date | None = None,
        grace_days: int = PROPOSAL_EXPIRY_GRACE_DAYS,
        commit: bool = True,
    ) -> list[WorkoutDeliveryProposal]:
        """Retire ``proposed`` rows whose workout date has passed, for every user.

        Batch 249.4. Deliberately narrow: it touches only rows still at
        ``proposed`` — an approved, pushed, failed or deleted proposal is a record
        of something that happened and is never rewritten — and only once the
        workout date is behind us by more than ``grace_days``. Nothing is deleted;
        the IR, payload and ``.ZWO`` stay exactly as they were, because these rows
        are also the measurement of how many eased offers were made and never
        taken (CI239-02).
        """
        cutoff = (as_of or _utcnow().date()) - timedelta(days=grace_days)
        stale = list(
            (
                await self.session.execute(
                    select(WorkoutDeliveryProposal).where(
                        WorkoutDeliveryProposal.status == STATUS_PROPOSED,
                        WorkoutDeliveryProposal.workout_date < cutoff,
                    )
                )
            )
            .scalars()
            .all()
        )
        for proposal in stale:
            proposal.status = STATUS_EXPIRED
        if not stale:
            return []
        if commit:
            await self.session.commit()
        else:
            await self.session.flush()
        return stale

    async def list_proposals(self, player: Profile) -> list[WorkoutDeliveryProposal]:
        result = await self.session.execute(
            select(WorkoutDeliveryProposal)
            .where(WorkoutDeliveryProposal.user_id == player.id)
            .order_by(WorkoutDeliveryProposal.created_at.desc())
            .limit(50)
        )
        return list(result.scalars().all())

    async def propose(
        self,
        *,
        player: Profile,
        planned_workout_id: uuid.UUID,
    ) -> WorkoutDeliveryProposal:
        workout = await self._planned_workout(player.id, planned_workout_id)
        ftp_watts = await self._ftp_watts(player.id)
        ir = build_structured_workout_ir(workout, ftp_watts=ftp_watts)
        return await self.propose_from_ir(player=player, workout=workout, ir=ir)

    async def propose_from_ir(
        self,
        *,
        player: Profile,
        workout: PlannedWorkout,
        ir: dict[str, Any],
        commit: bool = True,
    ) -> WorkoutDeliveryProposal:
        """Persist a delivery proposal from an already-built IR.

        Shared by the manual propose path (base IR) and Batch 13's executable
        coaching path (an Amber-adjusted or Red-substituted IR). The IR snapshot
        is the source of truth for the intervals.icu payload + ``.ZWO`` fallback.
        """
        proposal = WorkoutDeliveryProposal(
            user_id=player.id,
            planned_workout_id=workout.id,
            planned_workout_version=workout.version,
            workout_date=workout.workout_date,
            provider=PROVIDER_INTERVALS_ICU,
            status=STATUS_PROPOSED,
            proposed_at_utc=_utcnow(),
            structured_workout_ir=ir,
            intervals_payload=build_intervals_payload(ir),
            zwo_xml=build_zwo_xml(ir),
        )
        self.session.add(proposal)
        if commit:
            await self.session.commit()
            await self.session.refresh(proposal)
        else:
            await self.session.flush()
        return proposal

    async def record_failure(
        self,
        *,
        player: Profile,
        workout: PlannedWorkout,
        code: DeliveryFailureCode,
        stage: str,
        retryable: bool,
        detail: object,
        commit: bool = True,
    ) -> WorkoutDeliveryProposal:
        """Persist a delivery failure for a workout that could not produce an IR.

        Reuses the existing proposal row rather than adding a parallel status
        table. Repeated reconciliation updates the same failed workout/version,
        keeping the diagnostic durable without producing one row per scheduler
        pass. The structured JSON in ``last_error`` is also embedded in the IR
        stub so operators retain code/retryability and exact workout context.
        """
        failure = _delivery_failure(
            code=code,
            stage=stage,
            retryable=retryable,
            detail=detail,
            user_id=player.id,
            planned_workout_id=workout.id,
            planned_workout_version=workout.version,
        )
        proposal = await self.session.scalar(
            select(WorkoutDeliveryProposal)
            .where(
                WorkoutDeliveryProposal.user_id == player.id,
                WorkoutDeliveryProposal.planned_workout_id == workout.id,
                WorkoutDeliveryProposal.planned_workout_version == workout.version,
                WorkoutDeliveryProposal.status == STATUS_FAILED,
            )
            .order_by(WorkoutDeliveryProposal.created_at.desc())
            .limit(1)
        )
        if proposal is None:
            proposal = WorkoutDeliveryProposal(
                user_id=player.id,
                planned_workout_id=workout.id,
                planned_workout_version=workout.version,
                workout_date=workout.workout_date,
                provider=PROVIDER_INTERVALS_ICU,
                status=STATUS_FAILED,
                proposed_at_utc=_utcnow(),
                structured_workout_ir={
                    "version": 1,
                    "source": "delivery_failure",
                    "plannedWorkoutId": str(workout.id),
                    "plannedWorkoutVersion": workout.version,
                    "workoutDate": workout.workout_date.isoformat(),
                    "name": workout.title,
                    "deliveryFailure": failure,
                },
                intervals_payload={},
                zwo_xml="",
                last_error=_failure_json(failure),
            )
            self.session.add(proposal)
        else:
            failure_ir = dict(proposal.structured_workout_ir or {})
            failure_ir["deliveryFailure"] = failure
            proposal.structured_workout_ir = failure_ir
            proposal.last_error = _failure_json(failure)
        if commit:
            await self.session.commit()
            await self.session.refresh(proposal)
        else:
            await self.session.flush()
        return proposal

    async def retained_failure(
        self, *, workout: PlannedWorkout, excluding: WorkoutDeliveryProposal
    ) -> WorkoutDeliveryProposal | None:
        """The newest change for this exact plan version still kept as failed."""

        failed: WorkoutDeliveryProposal | None = await self.session.scalar(
            select(WorkoutDeliveryProposal)
            .where(
                WorkoutDeliveryProposal.user_id == workout.user_id,
                WorkoutDeliveryProposal.planned_workout_id == workout.id,
                WorkoutDeliveryProposal.planned_workout_version == workout.version,
                WorkoutDeliveryProposal.status == STATUS_FAILED,
                WorkoutDeliveryProposal.id != excluding.id,
            )
            .order_by(WorkoutDeliveryProposal.created_at.desc())
            .limit(1)
        )
        return failed

    async def mark_retry_delivered(
        self,
        *,
        workout: PlannedWorkout,
        delivered: WorkoutDeliveryProposal,
        commit: bool = True,
    ) -> WorkoutDeliveryProposal | None:
        """Resolve the durable failed intent after a replacement retry succeeds.

        Interval edits intentionally retain their new plan version and a failed
        proposal when intervals.icu is temporarily unavailable. Once normal
        reconciliation updates the old live event, the failed row is resolved so the
        latest status no longer says failed.

        Batch 335's rule, as the interval editor's save path follows it: the live row
        carries the change to Zwift, so the failed row stays ``approved`` and names that
        row. It never claims a push of its own (it once took the live row's event id and
        ``pushed`` too, so two rows said they delivered one event), and the autopush and
        same-day send skip it. The caller's delivery is the live row.
        """
        failed = await self.retained_failure(workout=workout, excluding=delivered)
        if failed is None:
            return None
        resolved_ir = dict(failed.structured_workout_ir or {})
        resolved_ir.pop("deliveryFailure", None)
        resolved_ir[DELIVERED_BY_KEY] = str(delivered.id)
        failed.structured_workout_ir = resolved_ir
        failed.status = STATUS_APPROVED
        failed.last_error = None
        if commit:
            await self.session.commit()
            await self.session.refresh(failed)
        else:
            await self.session.flush()
        return failed

    async def list_week_ahead(
        self,
        player: Profile,
        *,
        start_date: date,
        days: int = 7,
    ) -> tuple[list[WeekAheadEntry], list[WeekAheadDayActivities]]:
        """Upcoming deliverable (bike) workouts with their latest proposal.

        Powers the PWA week-ahead surface (Decision #31): the human sees the
        week, then propose → approve drives delivery. Strength/mobility days are
        omitted because only bike workouts can be delivered to Zwift.
        """
        end_date = start_date + timedelta(days=max(1, days) - 1)
        workouts = (
            (
                await self.session.execute(
                    select(PlannedWorkout)
                    .where(
                        PlannedWorkout.user_id == player.id,
                        PlannedWorkout.is_active.is_(True),
                        PlannedWorkout.workout_date >= start_date,
                        PlannedWorkout.workout_date <= end_date,
                    )
                    .order_by(
                        PlannedWorkout.workout_date.asc(),
                        PlannedWorkout.version.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        latest_by_workout = await self._latest_proposals_by_workout(player.id, start_date, end_date)
        activities_by_date = await self._activities_by_date(
            player.id, start_date, end_date, workouts
        )

        entries: list[WeekAheadEntry] = []
        for workout in workouts:
            structured = workout.structured_workout or {}
            if structured.get("format") != "bike":
                continue
            entries.append(
                WeekAheadEntry(
                    workout=workout,
                    proposal=latest_by_workout.get(workout.id),
                )
            )
        day_activities = [
            WeekAheadDayActivities(date=day, activities=activities)
            for day, activities in sorted(activities_by_date.items())
        ]
        return entries, day_activities

    async def _activities_by_date(
        self,
        user_id: uuid.UUID,
        start_date: date,
        end_date: date,
        workouts: Sequence[PlannedWorkout],
    ) -> dict[date, list[PlanActivity]]:
        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(
                        Activity.user_id == user_id,
                        Activity.start_utc >= datetime.combine(start_date, datetime.min.time()),
                        Activity.start_utc
                        < datetime.combine(end_date + timedelta(days=1), datetime.min.time()),
                    )
                    .order_by(Activity.start_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        completed_kinds_by_day: dict[date, set[PostActivityKind]] = {}
        for workout in workouts:
            if workout.status != "completed":
                continue
            kind = _planned_workout_activity_kind(workout)
            if kind is None:
                continue
            completed_kinds_by_day.setdefault(workout.workout_date, set()).add(kind)

        by_date: dict[date, list[PlanActivity]] = {}
        for activity in rows:
            kind = _post_activity_kind(activity)
            if kind is None:
                continue
            day = activity.start_utc.date()
            if kind in completed_kinds_by_day.get(day, set()):
                continue
            by_date.setdefault(day, []).append(PlanActivity(activity=activity, activity_kind=kind))
        return by_date

    async def _latest_proposals_by_workout(
        self,
        user_id: uuid.UUID,
        start_date: date,
        end_date: date,
    ) -> dict[uuid.UUID, WorkoutDeliveryProposal]:
        proposals = (
            (
                await self.session.execute(
                    select(WorkoutDeliveryProposal)
                    .where(
                        WorkoutDeliveryProposal.user_id == user_id,
                        WorkoutDeliveryProposal.workout_date >= start_date,
                        WorkoutDeliveryProposal.workout_date <= end_date,
                    )
                    .order_by(WorkoutDeliveryProposal.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest: dict[uuid.UUID, WorkoutDeliveryProposal] = {}
        for proposal in proposals:
            if proposal.planned_workout_id is None:
                continue
            latest.setdefault(proposal.planned_workout_id, proposal)
        return latest

    async def approve(
        self,
        *,
        player: Profile,
        proposal_id: uuid.UUID,
        commit: bool = True,
    ) -> WorkoutDeliveryProposal:
        proposal = await self._proposal(player.id, proposal_id)
        if proposal.status == STATUS_PUSHED:
            return proposal
        if proposal.status != STATUS_PROPOSED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Proposal cannot be approved from status {proposal.status}",
            )
        proposal.status = STATUS_APPROVED
        proposal.approved_at_utc = _utcnow()
        proposal.approved_by_profile_id = player.id
        proposal.last_error = None
        if commit:
            await self.session.commit()
            await self.session.refresh(proposal)
        else:
            await self.session.flush()
        return proposal

    async def push(
        self,
        *,
        player: Profile,
        proposal_id: uuid.UUID,
    ) -> WorkoutDeliveryProposal:
        proposal = await self._proposal(player.id, proposal_id)
        if proposal.status == STATUS_PUSHED:
            return proposal
        if delivered_elsewhere(proposal):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This change is already on Zwift",
            )
        if proposal.status not in {STATUS_APPROVED, STATUS_FAILED} or not proposal.approved_at_utc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Proposal must be approved before it can be pushed",
            )
        await self._assert_safe_for_rail(
            user_id=proposal.user_id,
            subject_date=proposal.workout_date,
            ir=dict(proposal.structured_workout_ir or {}),
        )
        try:
            result = await self.intervals_client.create_workout_event(proposal.intervals_payload)
        except HTTPException as exc:
            proposal.status = STATUS_FAILED
            proposal.last_error = _failure_json(
                _delivery_failure(
                    code="intervals_create_failed",
                    stage="push",
                    retryable=_http_failure_is_retryable(exc),
                    detail=exc.detail,
                    user_id=proposal.user_id,
                    planned_workout_id=proposal.planned_workout_id,
                    planned_workout_version=proposal.planned_workout_version,
                )
            )
            await self.session.commit()
            raise

        proposal.status = STATUS_PUSHED
        proposal.pushed_at_utc = _utcnow()
        proposal.intervals_event_id = result.event_id
        proposal.last_error = None
        await self.session.commit()
        await self.session.refresh(proposal)
        return proposal

    async def latest_delivered_for_date(
        self, user_id: uuid.UUID, workout_date: date
    ) -> WorkoutDeliveryProposal | None:
        """The live Zwift event for a calendar slot: the most recent proposal on
        ``workout_date`` that was pushed and still carries an intervals event id.

        Resolving by *date* (not planned-workout id) keeps re-syncs robust when a
        restructure re-versions the slot into a fresh ``planned_workouts`` row —
        the event already sitting on that day is the one to replace or move.
        """
        proposal: WorkoutDeliveryProposal | None = await self.session.scalar(
            select(WorkoutDeliveryProposal)
            .where(
                WorkoutDeliveryProposal.user_id == user_id,
                WorkoutDeliveryProposal.workout_date == workout_date,
                WorkoutDeliveryProposal.status == STATUS_PUSHED,
                WorkoutDeliveryProposal.intervals_event_id.is_not(None),
            )
            .order_by(WorkoutDeliveryProposal.created_at.desc())
            .limit(1)
        )
        return proposal

    async def live_event_for(
        self, user_id: uuid.UUID, workout: PlannedWorkout
    ) -> WorkoutDeliveryProposal | None:
        """The live Zwift event this session carries, or ``None`` (Batch 374).

        By its own id first. The date fallback serves events keyed to the slot before
        mixed days, so it is taken only for a ride, and never when the event belongs to
        another session still on the plan (Batch 335's rule for the daily check). Before
        this the fallback was not scoped: moving a Thursday's Dumbbells A
        to Monday once carried Thursday's sweet spot event with it and pointed
        its proposal at the strength row. A strength, flexibility or walking session
        never carries a Zwift event.
        """
        live = await self.latest_delivered_for_workout(user_id, workout.id)
        if live is not None:
            return live
        if not is_bike_workout_type(workout.workout_type):
            return None
        live = await self.latest_delivered_for_date(user_id, workout.workout_date)
        if live is None or live.planned_workout_id in (None, workout.id):
            return live
        owner = await self.session.get(PlannedWorkout, live.planned_workout_id)
        if owner is not None and owner.is_active and owner.id != workout.id:
            return None
        return live

    async def latest_delivered_for_workout(
        self, user_id: uuid.UUID, planned_workout_id: uuid.UUID
    ) -> WorkoutDeliveryProposal | None:
        """The live Zwift event for a specific planned workout.

        Batch 30 allows mixed days and append-to-occupied-day actions, so a date
        can legitimately carry more than one workout. Prefer the workout id for
        action routes; date lookup remains as the compatibility fallback for
        older delivery rows that were keyed to the slot before mixed days.
        """
        proposal: WorkoutDeliveryProposal | None = await self.session.scalar(
            select(WorkoutDeliveryProposal)
            .where(
                WorkoutDeliveryProposal.user_id == user_id,
                WorkoutDeliveryProposal.planned_workout_id == planned_workout_id,
                WorkoutDeliveryProposal.status == STATUS_PUSHED,
                WorkoutDeliveryProposal.intervals_event_id.is_not(None),
            )
            .order_by(WorkoutDeliveryProposal.created_at.desc())
            .limit(1)
        )
        return proposal

    async def create_event(
        self,
        *,
        proposal: WorkoutDeliveryProposal,
        ir: dict[str, Any],
        commit: bool = True,
    ) -> WorkoutDeliveryProposal:
        """Create a brand-new Zwift event for a proposal from ``ir``.

        Backs push-on-plan-set (the verdict-aware baseline, delivered without a
        per-workout approval — Decision #99/#319) and the replace/move fallback
        when a slot has no live event yet. On a cloud failure the proposal is
        marked ``failed`` with the error and re-raised; it is never recorded as
        delivered.
        """
        await self._assert_safe_for_rail(
            user_id=proposal.user_id,
            subject_date=proposal.workout_date,
            ir=ir,
        )
        payload = build_intervals_payload(ir)
        try:
            result = await self.intervals_client.create_workout_event(payload)
        except HTTPException as exc:
            proposal.status = STATUS_FAILED
            proposal.last_error = _failure_json(
                _delivery_failure(
                    code="intervals_create_failed",
                    stage="create_event",
                    retryable=_http_failure_is_retryable(exc),
                    detail=exc.detail,
                    user_id=proposal.user_id,
                    planned_workout_id=proposal.planned_workout_id,
                    planned_workout_version=proposal.planned_workout_version,
                )
            )
            if commit:
                await self.session.commit()
                await self.session.refresh(proposal)
            raise
        return await self._persist_event(proposal, ir, payload, result.event_id, commit=commit)

    async def replace_event(
        self,
        *,
        proposal: WorkoutDeliveryProposal,
        ir: dict[str, Any],
        commit: bool = True,
    ) -> WorkoutDeliveryProposal:
        """Re-sync a delivered workout's content in place (Edit / Approve-adjusted).

        The intervals.icu event is updated first; only once the cloud write
        succeeds is the new IR persisted, so a failed re-sync leaves local state
        honest (Decision #97) — the proposal keeps its previously-delivered IR plus
        a ``last_error`` note rather than claiming a change that never landed.
        """
        if not proposal.intervals_event_id:
            return await self.create_event(proposal=proposal, ir=ir, commit=commit)
        await self._assert_safe_for_rail(
            user_id=proposal.user_id,
            subject_date=proposal.workout_date,
            ir=ir,
        )
        payload = build_intervals_payload(ir)
        planned_workout_id, planned_workout_version = _ir_workout_context(proposal, ir)
        try:
            result = await self.intervals_client.update_workout_event(
                proposal.intervals_event_id, payload
            )
        except HTTPException as exc:
            proposal.last_error = _failure_json(
                _delivery_failure(
                    code="intervals_update_failed",
                    stage="replace_event",
                    retryable=_http_failure_is_retryable(exc),
                    detail=exc.detail,
                    user_id=proposal.user_id,
                    planned_workout_id=planned_workout_id,
                    planned_workout_version=planned_workout_version,
                )
            )
            if commit:
                await self.session.commit()
                await self.session.refresh(proposal)
            raise
        return await self._persist_event(proposal, ir, payload, result.event_id, commit=commit)

    async def move_event(
        self,
        *,
        proposal: WorkoutDeliveryProposal,
        new_date: date,
        ir: dict[str, Any] | None = None,
        commit: bool = True,
    ) -> WorkoutDeliveryProposal:
        """Move a delivered event to ``new_date`` (Swap day) by updating
        ``start_date_local`` in place. Honest on failure (Decision #97): the local
        ``workout_date`` only changes once the cloud move succeeds.

        Batch 335: ``ir``, when given, replaces the event's ride in the same cloud write,
        so a moved session can arrive with its plan ride rather than another day's easing.
        """
        ir = dict(ir if ir is not None else proposal.structured_workout_ir or {})
        ir["workoutDate"] = new_date.isoformat()
        await self._assert_safe_for_rail(
            user_id=proposal.user_id,
            subject_date=new_date,
            ir=ir,
        )
        if not proposal.intervals_event_id:
            proposal.workout_date = new_date
            return await self.create_event(proposal=proposal, ir=ir, commit=commit)
        payload = build_intervals_payload(ir)
        try:
            result = await self.intervals_client.update_workout_event(
                proposal.intervals_event_id, payload
            )
        except HTTPException as exc:
            proposal.last_error = _failure_json(
                _delivery_failure(
                    code="intervals_update_failed",
                    stage="move_event",
                    retryable=_http_failure_is_retryable(exc),
                    detail=exc.detail,
                    user_id=proposal.user_id,
                    planned_workout_id=proposal.planned_workout_id,
                    planned_workout_version=proposal.planned_workout_version,
                )
            )
            if commit:
                await self.session.commit()
                await self.session.refresh(proposal)
            raise
        proposal.workout_date = new_date
        return await self._persist_event(proposal, ir, payload, result.event_id, commit=commit)

    async def delete_event(
        self,
        *,
        proposal: WorkoutDeliveryProposal,
        commit: bool = True,
    ) -> WorkoutDeliveryProposal:
        """Delete a delivered event (Skip). Idempotent — a missing event is
        treated as already-gone by the client. Honest on failure (Decision #97):
        the proposal is only marked deleted once the cloud delete succeeds."""
        if proposal.intervals_event_id:
            try:
                await self.intervals_client.delete_workout_event(proposal.intervals_event_id)
            except HTTPException as exc:
                proposal.last_error = _failure_json(
                    _delivery_failure(
                        code="intervals_delete_failed",
                        stage="delete_event",
                        retryable=_http_failure_is_retryable(exc),
                        detail=exc.detail,
                        user_id=proposal.user_id,
                        planned_workout_id=proposal.planned_workout_id,
                        planned_workout_version=proposal.planned_workout_version,
                    )
                )
                if commit:
                    await self.session.commit()
                    await self.session.refresh(proposal)
                raise
        proposal.status = STATUS_DELETED
        proposal.last_error = None
        if commit:
            await self.session.commit()
            await self.session.refresh(proposal)
        else:
            await self.session.flush()
        return proposal

    async def _persist_event(
        self,
        proposal: WorkoutDeliveryProposal,
        ir: dict[str, Any],
        payload: dict[str, Any],
        event_id: str,
        *,
        commit: bool,
    ) -> WorkoutDeliveryProposal:
        proposal.structured_workout_ir = ir
        proposal.intervals_payload = payload
        proposal.zwo_xml = build_zwo_xml(ir)
        proposal.intervals_event_id = event_id
        proposal.status = STATUS_PUSHED
        proposal.pushed_at_utc = _utcnow()
        proposal.last_error = None
        if commit:
            await self.session.commit()
            await self.session.refresh(proposal)
        else:
            await self.session.flush()
        return proposal

    async def _planned_workout(
        self,
        user_id: uuid.UUID,
        planned_workout_id: uuid.UUID,
    ) -> PlannedWorkout:
        workout = await self.session.scalar(
            select(PlannedWorkout).where(
                PlannedWorkout.id == planned_workout_id,
                PlannedWorkout.user_id == user_id,
                PlannedWorkout.is_active.is_(True),
            )
        )
        if workout is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Planned workout not found",
            )
        return workout

    async def _proposal(
        self,
        user_id: uuid.UUID,
        proposal_id: uuid.UUID,
    ) -> WorkoutDeliveryProposal:
        proposal = await self.session.scalar(
            select(WorkoutDeliveryProposal).where(
                WorkoutDeliveryProposal.id == proposal_id,
                WorkoutDeliveryProposal.user_id == user_id,
            )
        )
        if proposal is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workout delivery proposal not found",
            )
        return proposal

    async def _ftp_watts(self, user_id: uuid.UUID) -> int:
        profile_section = await self.session.scalar(
            select(KnowledgeBase).where(
                KnowledgeBase.user_id == user_id,
                KnowledgeBase.section == "profile",
                KnowledgeBase.is_active.is_(True),
            )
        )
        if profile_section and isinstance(profile_section.content, dict):
            ftp = profile_section.content.get("ftpWatts")
            if isinstance(ftp, int) and ftp > 0:
                return ftp
        return DEFAULT_FTP_WATTS


def _expand_step(raw_step: dict[str, Any], workout_target: str | None) -> list[dict[str, Any]]:
    label = str(raw_step.get("label") or "Step")
    phase = _phase(label)
    target_text = str(raw_step.get("target") or workout_target or label)
    cadence = _cadence(raw_step)

    block = raw_step.get("block")
    if block is not None:
        return _expand_interval_block(label, phase, block)

    ramp = raw_step.get("ramp")
    if ramp is not None:
        # Ramp raw-step form (Batch 67): ``{"label", "minutes", "ramp": [startPct, endPct]}``
        # authors a genuine ramp (powerStartPct != powerEndPct) — the warm-up/cool-down
        # shape the plan needs. Without this, _expand_step could only emit steady steps,
        # so every "warm-up" landed flat.
        if "minutes" not in raw_step:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Ramp step {label!r} needs a 'minutes' duration",
            )
        if not isinstance(ramp, (list, tuple)) or len(ramp) != 2:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Ramp step {label!r} 'ramp' must be [startPct, endPct]",
            )
        duration = int(float(raw_step["minutes"]) * 60)
        start_pct = _ramp_pct(ramp[0], label)
        end_pct = _ramp_pct(ramp[1], label)
        return [_step(label, phase, duration, start_pct, end_pct, cadence)]

    if "minutes" in raw_step:
        duration = int(float(raw_step["minutes"]) * 60)
        pct = _power_pct(target_text)
        return [_step(label, phase, duration, pct, pct, cadence)]

    pattern = str(raw_step.get("pattern") or "")
    if not pattern:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Workout step {label!r} has no duration or pattern",
        )
    return _expand_pattern(
        label, phase, pattern, target_text, cadence, int(raw_step.get("repeats") or 1)
    )


def _expand_interval_block(
    label: str,
    phase: str,
    raw_block: Any,
) -> list[dict[str, Any]]:
    """Expand Batch 147's additive, first-class work/rest source block.

    Durations are stored as integer seconds so sub-minute efforts round-trip
    without the legacy pattern string's parsing ambiguity. Work and rest carry
    independent power and cadence; a zero-duration rest emits no recovery step.
    """
    if not isinstance(raw_block, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Interval block {label!r} must be an object",
        )
    repeat = _bounded_block_int(
        raw_block.get("repeat"),
        "repeat",
        minimum=INTERVAL_BLOCK_MIN_REPEATS,
        maximum=INTERVAL_BLOCK_MAX_REPEATS,
    )
    work = _block_leg(raw_block.get("work"), "work", allow_zero_duration=False)
    rest = _block_leg(raw_block.get("rest"), "rest", allow_zero_duration=True)

    steps: list[dict[str, Any]] = []
    for idx in range(repeat):
        suffix = f"{idx + 1}/{repeat}"
        steps.append(
            _step(
                f"{label} work {suffix}",
                phase,
                work["durationSec"],
                work["powerPct"],
                work["powerPct"],
                work["cadenceRpm"],
            )
        )
        if rest["durationSec"] > 0:
            steps.append(
                _step(
                    f"{label} recovery {suffix}",
                    phase,
                    rest["durationSec"],
                    rest["powerPct"],
                    rest["powerPct"],
                    rest["cadenceRpm"],
                )
            )
    return steps


class _BlockLeg(TypedDict):
    durationSec: int
    powerPct: int
    cadenceRpm: int | None


def _block_leg(raw_leg: Any, name: str, *, allow_zero_duration: bool) -> _BlockLeg:
    if raw_leg is None and name == "rest":
        raw_leg = {"durationSec": 0, "powerPct": 55}
    if not isinstance(raw_leg, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Interval block {name} must be an object",
        )
    duration = _bounded_block_int(
        raw_leg.get("durationSec"),
        f"{name}.durationSec",
        minimum=(
            INTERVAL_BLOCK_MIN_REST_DURATION_SEC
            if allow_zero_duration
            else INTERVAL_BLOCK_MIN_WORK_DURATION_SEC
        ),
        maximum=(
            INTERVAL_BLOCK_MAX_REST_DURATION_SEC
            if allow_zero_duration
            else INTERVAL_BLOCK_MAX_WORK_DURATION_SEC
        ),
    )
    power = _bounded_block_int(
        raw_leg.get("powerPct"),
        f"{name}.powerPct",
        minimum=INTERVAL_BLOCK_MIN_POWER_PCT,
        maximum=INTERVAL_BLOCK_MAX_POWER_PCT,
    )
    cadence_raw = raw_leg.get("cadenceRpm")
    cadence = (
        None
        if cadence_raw is None
        else _bounded_block_int(
            cadence_raw,
            f"{name}.cadenceRpm",
            minimum=INTERVAL_BLOCK_MIN_CADENCE_RPM,
            maximum=INTERVAL_BLOCK_MAX_CADENCE_RPM,
        )
    )
    return {"durationSec": duration, "powerPct": power, "cadenceRpm": cadence}


def _bounded_block_int(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        parsed = -1
    else:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = -1
    if parsed < minimum or parsed > maximum:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Interval block {field} must be between {minimum} and {maximum}",
        )
    return parsed


def _expand_pattern(
    label: str,
    phase: str,
    pattern: str,
    target_text: str,
    cadence: int | None,
    repeats: int,
) -> list[dict[str, Any]]:
    local_repeats = 1
    rest = pattern.strip()
    match = re.match(r"(?P<count>\d+)\s*x\s+(?P<rest>.+)", rest, flags=re.IGNORECASE)
    if match:
        local_repeats = int(match.group("count"))
        rest = match.group("rest")

    parts = [part.strip() for part in rest.split("/") if part.strip()]
    if len(parts) == 1:
        duration = _duration_sec(parts[0])
        pct = _power_pct(target_text)
        return [_step(label, phase, duration, pct, pct, cadence)]
    if len(parts) != 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Workout pattern {pattern!r} is not deliverable",
        )

    on_duration = _duration_sec(parts[0])
    off_duration = _duration_sec(parts[1])
    on_pct = _power_pct(target_text)
    off_pct = _power_pct(parts[1], fallback=50)
    total_repeats = max(1, repeats) * max(1, local_repeats)
    steps: list[dict[str, Any]] = []
    for idx in range(total_repeats):
        suffix = f"{idx + 1}/{total_repeats}"
        steps.append(_step(f"{label} work {suffix}", phase, on_duration, on_pct, on_pct, cadence))
        steps.append(
            _step(f"{label} recovery {suffix}", phase, off_duration, off_pct, off_pct, None)
        )
    return steps


def _step(
    label: str,
    phase: str,
    duration_sec: int,
    power_start_pct: int,
    power_end_pct: int,
    cadence_rpm: int | None,
) -> dict[str, Any]:
    kind = "ramp" if power_start_pct != power_end_pct else "steady"
    step: dict[str, Any] = {
        "label": label,
        "phase": phase,
        "kind": kind,
        "durationSec": duration_sec,
        "powerStartPct": power_start_pct,
        "powerEndPct": power_end_pct,
    }
    if cadence_rpm:
        step["cadenceRpm"] = cadence_rpm
    return step


def _phase(label: str) -> str:
    lower = label.lower()
    if "warm" in lower or "settle" in lower:
        return "warmup"
    if "cool" in lower:
        return "cooldown"
    return "interval"


def _duration_sec(text: str) -> int:
    match = re.search(r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m)\b", text, re.I)
    if not match:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Could not parse workout duration from {text!r}",
        )
    value = float(match.group(1))
    unit = match.group(2).lower()
    return int(value if unit.startswith("s") else value * 60)


def _cadence(raw_step: dict[str, Any]) -> int | None:
    explicit = raw_step.get("cadenceRpm")
    if isinstance(explicit, int) and explicit > 0:
        return explicit
    haystack = f"{raw_step.get('target', '')} {raw_step.get('pattern', '')}"
    match = re.search(r"(\d+)\s*rpm\b", haystack, re.I)
    if match:
        return int(match.group(1))
    return None


def _ramp_pct(value: Any, label: str) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Ramp step {label!r} has a non-numeric power {value!r}",
        ) from None


# Range separators seen in the plan text: ASCII hyphen plus the unicode dash family
# (hyphen U+2010, non-breaking hyphen U+2011, figure dash U+2012, en dash U+2013,
# em dash U+2014, horizontal bar U+2015) and the minus sign U+2212. The plan uses an
# en dash ("65–72%"), which the old ASCII-only regex missed — so it fell through to the
# single-% branch and grabbed the *top* of the band (72), grading a fine Z2 "under".
_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[-‐-―−]\s*(\d+(?:\.\d+)?)\s*%")


def _power_pct(text: str, *, fallback: int | None = None) -> int:
    range_match = _RANGE_RE.search(text)
    if range_match:
        # Collapse a band to its midpoint so "65-72%" delivers ~68% (and grades a
        # 64.9% ride "on" within ±5, not "under" against 72).
        return round((float(range_match.group(1)) + float(range_match.group(2))) / 2)
    single_match = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    if single_match:
        return round(float(single_match.group(1)))

    lower = text.lower()
    zone_map = [
        ("threshold", 98),
        ("sweet spot", 91),
        ("tempo", 80),
        ("upper zone 1", 55),
        ("low zone 2", 60),
        ("zone 2", 65),
        ("endurance", 65),
        ("easy", 50),
        ("recovery", 50),
        ("spin-up", 85),
    ]
    for needle, pct in zone_map:
        if needle in lower:
            return pct
    if fallback is not None:
        return fallback
    # No silent 55% fallback (Batch 67): an unresolvable target must fail loudly at
    # propose/import rather than deliver a plausible-looking flat easy ride to Zwift.
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Could not resolve a power target from {text!r}",
    )


def _intervals_description(ir: dict[str, Any]) -> str:
    lines = ["CheckMark approved workout", ""]
    for step in ir["steps"]:
        duration = _intervals_duration(int(step["durationSec"]))
        cadence = f" {step['cadenceRpm']}rpm" if step.get("cadenceRpm") else ""
        start_pct = int(step["powerStartPct"])
        end_pct = int(step["powerEndPct"])
        if step["kind"] == "ramp":
            target = f"ramp {start_pct}-{end_pct}%"
        else:
            target = f"{end_pct}%"
        lines.append(f"- {duration} {target}{cadence}")
    return "\n".join(lines)


def _intervals_duration(seconds: int) -> str:
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds}s"


def _zwo_power(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")

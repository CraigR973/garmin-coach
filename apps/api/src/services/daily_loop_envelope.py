"""Assemble the ``/api/v1/daily-loop`` envelope (Batch 251, CR236-09).

``routers/daily_loop.py`` was 1,747 lines holding 45 DTOs, a 261-line ``build_envelope``,
a Dreo fan client wrapper and a background generation task — around **four** routes.
Two concrete defects followed from one file owning transport, serialization,
orchestration and a device client: ``build_envelope`` performs a write and a commit
because it was the only place that saw the assembled suggestion, and the background
task's need for input sync forced a router to import a private scheduler helper.

The background task went to ``services/morning_pipeline`` (CR236-02). Everything
that turns stored rows into the envelope lives here, where the REM-assignment write
has a testable home that is not a serializer inside a router. The fan helpers come
too: they build ``FanStateOut`` from a ``DreoFanClient`` snapshot, so they are
serialization — the device client itself already lives in ``services/dreo_fan``.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth import CurrentUser
from src.config import settings
from src.models.coaching import (
    Analysis,
    BriefGenerationStatus,
    DailyMetric,
    Feedback,
    KnowledgeBase,
    ManualEntry,
    PlanBlock,
    PlannedWorkout,
    Sleep,
)
from src.routers.daily_loop_schemas import (
    ActiveHolidayWindowOut,
    AnalysisOut,
    ApiMeta,
    BreathworkBriefOut,
    BreathworkSessionOut,
    BreathworkWindowStatsOut,
    BriefGenerationStatusOut,
    ChestFollowUpOut,
    ChronicSuggestionsOut,
    DailyLoopData,
    DailyLoopEnvelope,
    DailyMetricOut,
    DataQualityWarningOut,
    DeliveryStateOut,
    FanStateOut,
    FeverFollowUpOut,
    FtpTestOut,
    HolidayStateOut,
    LiveRideOut,
    LoopStateOut,
    ManualEntryOut,
    NextPlanOut,
    PendingPostActivityOut,
    PlannedWorkoutOut,
    PostFlexibilityAnalysisOut,
    PostStrengthAnalysisOut,
    PostWalkAnalysisOut,
    PostWorkoutAnalysisOut,
    RemInterventionCheckInOut,
    SleepOut,
    SleepProjectionOut,
    StrengthBriefOut,
    StrengthSessionOut,
    ThermalStateOut,
    TonightAdviceCheckInOut,
    TonightAdviceOut,
    WalkingBriefOut,
    WalkingSessionOut,
    WalkingWindowStatsOut,
    WindowStatsOut,
    ZwiftRailOut,
)
from src.routers.feedback import serialize_feedback
from src.services.block_generator import STATUS_DRAFT as BLOCK_STATUS_DRAFT
from src.services.breathwork_brief import BreathworkBriefResult
from src.services.brief_generation_status import (
    STATUS_FAILED,
    STATUS_GENERATING,
    BriefGenerationStatusService,
)
from src.services.chronic_patterns import ChronicPatternSuggestionService
from src.services.coach_policy import GENERATED_BLOCK_SECTION
from src.services.daily_loop import DeliveryState
from src.services.day_sessions import load_day
from src.services.disruption_cause import cause_line
from src.services.dreo_fan import (
    DreoConnectionError,
    DreoCredentialsError,
    DreoFanClient,
    DreoFanError,
)
from src.services.environment_freshness import is_hive_temperature_fresh
from src.services.experiment_loop import ExperimentLoopService, rotation_from_assignment
from src.services.fan_control import describe_fan_intent
from src.services.ftp_test import FtpTestService
from src.services.graded_morning import brief_is_written, brief_written_at
from src.services.holiday_return import return_line
from src.services.live_ride import LiveRide
from src.services.medicines_check import medicines_question_due
from src.services.morning_verdict import MEDICAL_BOUNDARY_STANDING_LINE, SECOND_CHOICE_ORDERS
from src.services.move_offer import open_move_offer
from src.services.post_activity_analysis import (
    post_activity_kind,
)
from src.services.return_floor_line import floor_lines
from src.services.sleep_projection import SleepProjectionResult
from src.services.sleep_projection_context import SleepProjectionContextService
from src.services.strength_brief import StrengthBriefResult
from src.services.symptom_check import (
    EASING_CHEST_FOLLOW_UP,
    EASING_CHEST_QUESTION,
    EASING_FEVER_FOLLOW_UP,
    FEVER_FOLLOW_UP_ANSWERS,
    FOLLOW_UP_ANSWERS,
    SYMPTOMS_CHEST_HEART,
    SYMPTOMS_FEVER_ACHES,
)
from src.services.todays_call import (
    STATE_SWAP_RECOMMENDED,
    lines_beside_move,
    lines_without_move,
    needs_plan_week,
    stored_call,
    todays_call,
)
from src.services.tonight_advice import FOLLOW_ANSWERS
from src.services.verdict_grading import FLOOR_HARD_WORK_TO_EASY
from src.services.walking_brief import WalkingBriefResult
from src.services.weekly_mix import WeeklyMixService
from src.services.zwift_rail import current_rail

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


def _generated_at() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")


def _local_time(timezone_name: str) -> time:
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo("UTC")
    return datetime.now(zone).time()


def local_today(timezone_name: str) -> date:
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo("UTC")
    return datetime.now(zone).date()


def _fallback_fans(
    *,
    auto_enabled: bool,
    timezone_name: str,
    fresh_temperature_c: float | None,
) -> list[FanStateOut]:
    intent = describe_fan_intent(
        _local_time(timezone_name), fresh_temperature_c, auto_enabled=auto_enabled
    )
    return [
        FanStateOut(
            id="default",
            label="Bedroom fan",
            model=None,
            autoEnabled=intent.auto_enabled,
            autoTarget=True,
            mode=intent.mode,
            isOn=intent.is_on,
            speed=intent.speed,
            oscillating=None,
            presetMode=None,
            respondingToC=intent.responding_to_c,
            nextOnLocalTime=intent.next_on_local_time,
        )
    ]


def _read_fans(
    *,
    auto_enabled: bool,
    timezone_name: str,
    fresh_temperature_c: float | None,
) -> list[FanStateOut]:
    client = DreoFanClient()
    try:
        client.connect()
        intent = describe_fan_intent(
            _local_time(timezone_name), fresh_temperature_c, auto_enabled=auto_enabled
        )
        fans: list[FanStateOut] = []
        for snapshot in client.read_all_states():
            is_auto_target = snapshot.info.auto_target
            fans.append(
                FanStateOut(
                    id=snapshot.info.fan_id,
                    label=snapshot.info.label,
                    model=snapshot.info.model,
                    autoEnabled=(intent.auto_enabled if is_auto_target else False),
                    autoTarget=is_auto_target,
                    mode=(intent.mode if is_auto_target else "manual"),
                    isOn=(intent.is_on if is_auto_target else snapshot.state.is_on),
                    speed=(intent.speed if is_auto_target else snapshot.state.fan_speed),
                    oscillating=snapshot.state.oscillating,
                    presetMode=snapshot.state.preset_mode,
                    respondingToC=(intent.responding_to_c if is_auto_target else None),
                    nextOnLocalTime=(intent.next_on_local_time if is_auto_target else None),
                )
            )
        return fans or _fallback_fans(
            auto_enabled=auto_enabled,
            timezone_name=timezone_name,
            fresh_temperature_c=fresh_temperature_c,
        )
    finally:
        client.close()


def _serialize_manual_entry(entry: ManualEntry | None) -> ManualEntryOut | None:
    if entry is None:
        return None
    return ManualEntryOut(
        id=str(entry.id),
        userId=str(entry.user_id),
        plannedWorkoutId=str(entry.planned_workout_id) if entry.planned_workout_id else None,
        activityId=str(entry.activity_id) if entry.activity_id else None,
        plannedWorkoutVersion=entry.planned_workout_version,
        entryDate=entry.entry_date.isoformat(),
        entryAtUtc=_dt(entry.entry_at_utc) or "",
        bpSystolic=entry.bp_systolic,
        bpDiastolic=entry.bp_diastolic,
        subjectiveScore=entry.subjective_score,
        rpe=entry.rpe,
        feel=entry.feel,
        adherenceStatus=entry.adherence_status,
        actualWorkoutJson=entry.actual_workout_json,
        supplementsJson=entry.supplements_json,
        foodJson=entry.food_json,
        sleepSetupJson=entry.sleep_setup_json,
        remInterventionFeedbackJson=(entry.rem_intervention_feedback_json or None),
        symptoms=entry.symptoms,
        notes=entry.notes,
    )


def _normalize_api_verdict(verdict: str | None) -> str | None:
    if not verdict:
        return None
    return verdict.strip().lower()


def _serialize_analysis(
    analysis: Analysis | None,
    feedback: Feedback | None = None,
    *,
    in_plan_week: bool | None = None,
) -> AnalysisOut | None:
    if analysis is None:
        return None
    verdict = (
        analysis.context_packet.get("verdict", {})
        if isinstance(analysis.context_packet, dict)
        else {}
    )
    environment = (
        analysis.context_packet.get("environment", {})
        if isinstance(analysis.context_packet, dict)
        else {}
    )
    thermal_review = environment.get("thermalReview", {}) if isinstance(environment, dict) else {}
    metrics_vs_baselines = (
        analysis.context_packet.get("metricsVsBaselines", [])
        if isinstance(analysis.context_packet, dict)
        else []
    )
    age_comparison = (
        analysis.context_packet.get("ageComparison", {})
        if isinstance(analysis.context_packet, dict)
        else {}
    )
    acute_physiology = verdict.get("acutePhysiology", {}) if isinstance(verdict, dict) else {}
    if not isinstance(acute_physiology, dict):
        acute_physiology = {}
    # The standing boundary is a product invariant, including for a stored
    # pre-Batch-246 analysis during the narrow deploy/regeneration window.
    acute_physiology = {
        **acute_physiology,
        "standingLine": MEDICAL_BOUNDARY_STANDING_LINE,
    }
    # Batch 297: what the notes reader found; absent on a read stored before it.
    notes = verdict.get("notesReading") if isinstance(verdict, dict) else None
    light_week_hold = _light_week_hold(verdict)
    return AnalysisOut(
        id=str(analysis.id),
        generatedAtUtc=_dt(analysis.generated_at_utc) or "",
        verdict=_normalize_api_verdict(analysis.verdict),
        promptVersion=analysis.prompt_version,
        modelName=analysis.model_name,
        outputMarkdown=analysis.output_markdown,
        planAdjustments=(verdict.get("planAdjustments", []) if isinstance(verdict, dict) else []),
        reasons=verdict.get("reasons", []) if isinstance(verdict, dict) else [],
        readinessInterpretation=verdict.get("readinessInterpretation")
        if isinstance(verdict, dict)
        else None,
        thermalReview=thermal_review if isinstance(thermal_review, dict) else {},
        metricsVsBaselines=metrics_vs_baselines if isinstance(metrics_vs_baselines, list) else [],
        ageComparison=age_comparison if isinstance(age_comparison, dict) else {},
        swapSuggestion=(
            verdict.get("swapSuggestion")
            if isinstance(verdict, dict) and isinstance(verdict.get("swapSuggestion"), dict)
            else None
        ),
        weeklyMix=(
            verdict.get("weeklyMix")
            if isinstance(verdict, dict) and isinstance(verdict.get("weeklyMix"), dict)
            else None
        ),
        todayActions=(
            verdict.get("todayActions", [])
            if isinstance(verdict, dict) and isinstance(verdict.get("todayActions"), list)
            else []
        ),
        acutePhysiology=acute_physiology,
        feedback=serialize_feedback(feedback) if feedback is not None else None,
        verdictEngine=(
            str(verdict["engine"])
            if isinstance(verdict, dict) and isinstance(verdict.get("engine"), str)
            else None
        ),
        verdictHeld=bool(isinstance(verdict, dict) and verdict.get("held") is True),
        verdictLightWeekHold=light_week_hold,
        verdictSummary=_graded_summary(verdict),
        verdictCause=(
            cause_line(analysis.context_packet)
            if isinstance(analysis.context_packet, dict)
            else None
        ),
        verdictReturn=(
            return_line(analysis.context_packet)
            if isinstance(analysis.context_packet, dict)
            else None
        ),
        # Batch 408: today's hard session repeats his last one, after a break.
        verdictRepeats=(
            floor_lines(analysis.context_packet)
            if isinstance(analysis.context_packet, dict)
            else []
        ),
        notesAsk=bool(isinstance(notes, dict) and notes.get("askSymptomQuestion") is True),
        notesAskWords=(
            str(notes["askWords"])
            if isinstance(notes, dict) and isinstance(notes.get("askWords"), str)
            else None
        ),
        notesAskEases=_chest_question_eases(verdict),
        notesAskSource=(
            str(notes["askSource"])
            if isinstance(notes, dict) and isinstance(notes.get("askSource"), str)
            else None
        ),
        notesReadingStatus=(
            str(notes["status"])
            if isinstance(notes, dict) and isinstance(notes.get("status"), str)
            else None
        ),
        briefWrittenAtUtc=brief_written_at(analysis.raw_response),
        todaysCall=stored_call(analysis.context_packet, in_plan_week=in_plan_week).to_packet(),
        chestFollowUp=_chest_follow_up(verdict),
        feverFollowUp=_fever_follow_up(verdict),
    )


def _graded_summary(verdict: Any) -> str | None:
    """The graded verdict's one-line reason, as stored (Batch 317).

    The words were signed off in Batch 296 and every graded morning has stored them, but
    no screen showed them until Home's hero did. A morning the ladder graded has none.
    """
    graded = verdict.get("graded") if isinstance(verdict, dict) else None
    summary = graded.get("summary") if isinstance(graded, dict) else None
    return summary if isinstance(summary, str) and summary else None


async def _in_plan_week(db: AsyncSession, user_id: uuid.UUID, day: date) -> bool:
    """Does a plan block cover ``day``? Batch 313's rest-day rule, for a morning stored
    before it with nothing planned."""
    found = await db.scalar(
        select(PlanBlock.id)
        .where(
            PlanBlock.user_id == user_id,
            PlanBlock.start_date <= day,
            PlanBlock.end_date >= day,
        )
        .limit(1)
    )
    return found is not None


def _chest_question_eases(verdict: Any) -> bool:
    """Is Home's question holding today's hard session at an easy ride? (Batch 303)

    True when his note may mean a chest or heart symptom, he has not answered, and the
    stored morning swapped a hard session for an easy spin because of it. With no hard
    session planned nothing was eased; on an easy day back after a fever the session is
    eased whatever he answers. In both the card keeps its ordinary line, because
    answering would not bring the session back.
    """
    if not isinstance(verdict, dict):
        return False
    notes = verdict.get("notesReading")
    graded = verdict.get("graded")
    return bool(
        isinstance(notes, dict)
        and notes.get("askSymptomQuestion") is True
        and notes.get("chestQuestion") is True
        and isinstance(graded, dict)
        and graded.get("floor") == FLOOR_HARD_WORK_TO_EASY
        and graded.get("easing") == EASING_CHEST_QUESTION
    )


async def _zwift_rail(db: AsyncSession, timezone_name: str) -> ZwiftRailOut:
    """Whether rides reach Zwift, from the newest reading of the account (Batch 326)."""
    view = await current_rail(db, now=datetime.now(UTC), timezone_name=timezone_name)
    return ZwiftRailOut(
        state=view.state.value,
        pauseDate=view.pause_date.isoformat() if view.pause_date else None,
        showLoginReminder=view.show_login_reminder,
        checkedAtUtc=_dt(view.checked_at_utc),
    )


async def _ftp_test(db: AsyncSession, user_id: uuid.UUID, day: date) -> FtpTestOut | None:
    """A ramp test's result while it waits for his decision (Batch 336.1)."""
    offer = await FtpTestService(db).offer(user_id, day)
    if offer is None:
        return None
    low, high = offer.own_number_range
    return FtpTestOut(
        plannedWorkoutId=str(offer.planned_workout_id),
        testDate=offer.test_date.isoformat(),
        bestMinuteWatts=offer.best_minute_watts,
        ftpWatts=offer.ftp_watts,
        currentFtpWatts=offer.current_ftp_watts,
        ownNumberMin=low,
        ownNumberMax=high,
    )


async def _next_plan(
    db: AsyncSession, user_id: uuid.UUID, day: date, *, at_block_boundary: bool
) -> NextPlanOut | None:
    """His next plan's draft, while it waits for him and his plan ends (Batch 323).

    From the block boundary (the 13th block, his taper week) and on any day no plan block
    covers, while the builder holds an unlocked draft. Only four fields of the draft are
    read, so Home's poll never loads the plan itself.
    """
    if not at_block_boundary and await _in_plan_week(db, user_id, day):
        return None
    content = KnowledgeBase.content
    row = (
        await db.execute(
            select(
                content["status"].astext,
                content["planName"].astext,
                content["startDate"].astext,
                content["endDate"].astext,
            )
            .where(
                KnowledgeBase.user_id == user_id,
                KnowledgeBase.section == GENERATED_BLOCK_SECTION,
                KnowledgeBase.is_active.is_(True),
            )
            .limit(1)
        )
    ).first()
    if row is None or row[0] != BLOCK_STATUS_DRAFT or not row[2] or not row[3]:
        return None
    return NextPlanOut(planName=row[1] or "Your next plan", startDate=row[2], endDate=row[3])


def _chest_follow_up(verdict: Any) -> ChestFollowUpOut | None:
    """Home's chest or heart follow-up for this stored morning, or ``None`` (Batch 315).

    Shown while the follow-up the morning recorded is open, except on a morning that
    carries the chest-or-heart floor itself: its own warning says what to do today, and
    the next morning asks again.
    """
    if not isinstance(verdict, dict):
        return None
    acute = verdict.get("acutePhysiology")
    symptoms = acute.get("symptoms") if isinstance(acute, dict) else None
    if not isinstance(symptoms, dict):
        return None
    record = symptoms.get("chestFollowUp")
    if not isinstance(record, dict) or record.get("open") is not True:
        return None
    if symptoms.get("triggered") is True and symptoms.get("answer") == SYMPTOMS_CHEST_HEART:
        return None
    try:
        reported_on = date.fromisoformat(str(record.get("reportedOn")))
    except ValueError:
        return None
    graded = verdict.get("graded")
    answer = record.get("answer")
    return ChestFollowUpOut(
        reportedOn=reported_on.isoformat(),
        reportedWeekday=reported_on.strftime("%A"),
        answer=answer if answer in FOLLOW_UP_ANSWERS else None,
        # Batch 339: the follow-up now applies on a day with no hard session too, so
        # "eases" still means a hard session was made an easy ride today.
        eases=bool(
            isinstance(graded, dict)
            and graded.get("floor") == FLOOR_HARD_WORK_TO_EASY
            and graded.get("easing") == EASING_CHEST_FOLLOW_UP
            and any(
                isinstance(item, dict) and item.get("action") == "recovery"
                for item in graded.get("actions") or []
            )
        ),
    )


def _fever_follow_up(verdict: Any) -> FeverFollowUpOut | None:
    """Home's fever follow-up for this stored morning, or ``None`` (Batch 364).

    Shown while the follow-up the morning recorded is open, except on a morning that
    carries the fever floor itself: its own warning says what to do today, and the next
    morning asks again.
    """
    if not isinstance(verdict, dict):
        return None
    acute = verdict.get("acutePhysiology")
    symptoms = acute.get("symptoms") if isinstance(acute, dict) else None
    if not isinstance(symptoms, dict):
        return None
    record = symptoms.get("feverFollowUp")
    if not isinstance(record, dict) or record.get("open") is not True:
        return None
    if symptoms.get("triggered") is True and symptoms.get("answer") == SYMPTOMS_FEVER_ACHES:
        return None
    try:
        reported_on = date.fromisoformat(str(record.get("reportedOn")))
    except ValueError:
        return None
    graded = verdict.get("graded")
    answer = record.get("answer")
    return FeverFollowUpOut(
        reportedOn=reported_on.isoformat(),
        reportedWeekday=reported_on.strftime("%A"),
        answer=answer if answer in FEVER_FOLLOW_UP_ANSWERS else None,
        eases=bool(
            isinstance(graded, dict)
            and graded.get("floor") == FLOOR_HARD_WORK_TO_EASY
            and graded.get("easing") == EASING_FEVER_FOLLOW_UP
            and any(
                isinstance(item, dict) and item.get("action") == "recovery"
                for item in graded.get("actions") or []
            )
        ),
    )


def _light_week_hold(verdict: Any) -> str | None:
    """The light week's name when the graded verdict held today's session in it.

    Batch 298: in W12 and W13 a concern holds the session, and Home said "Take it a bit
    easier" beside a plan line that kept it. A packet stored before the week was named
    gives ``None``, and the hero keeps its usual words. Since Batch 300 only a mild
    concern holds it: a clearly-off morning carries no ``hold_targets`` action, so it
    gives ``None`` and reads as any other Amber.
    """

    graded = verdict.get("graded") if isinstance(verdict, dict) else None
    if not isinstance(graded, dict):
        return None
    references = graded.get("references")
    week = references.get("lightWeek") if isinstance(references, dict) else None
    actions = graded.get("actions")
    held = isinstance(actions, list) and any(
        isinstance(item, dict) and item.get("action") == "hold_targets" for item in actions
    )
    return week if held and isinstance(week, str) else None


def _serialize_post_workout_analysis(
    analysis: Analysis,
    post_ride_checkin: ManualEntry | None,
    feedback: Feedback | None = None,
) -> PostWorkoutAnalysisOut:
    packet = analysis.context_packet if isinstance(analysis.context_packet, dict) else {}
    activity = packet.get("activity", {}) if isinstance(packet.get("activity", {}), dict) else {}
    recovery_decision = (
        packet.get("recoveryDecision", {})
        if isinstance(packet.get("recoveryDecision", {}), dict)
        else {}
    )
    time_series_summary = (
        packet.get("timeSeriesSummary", {})
        if isinstance(packet.get("timeSeriesSummary", {}), dict)
        else {}
    )
    raw_intervals = packet.get("intervals")
    intervals = (
        [item for item in raw_intervals if isinstance(item, dict)]
        if isinstance(raw_intervals, list)
        else []
    )
    execution = packet.get("execution")
    execution = execution if isinstance(execution, dict) else {}
    tomorrow_impact = packet.get("tomorrowImpact")
    return PostWorkoutAnalysisOut(
        id=str(analysis.id),
        activityId=str(analysis.activity_id) if analysis.activity_id else None,
        plannedWorkoutId=(
            str(analysis.planned_workout_id) if analysis.planned_workout_id else None
        ),
        activityName=(
            activity.get("activityName") if isinstance(activity.get("activityName"), str) else None
        ),
        activityType=(
            activity.get("activityType") if isinstance(activity.get("activityType"), str) else None
        ),
        generatedAtUtc=_dt(analysis.generated_at_utc) or "",
        promptVersion=analysis.prompt_version,
        modelName=analysis.model_name,
        outputMarkdown=analysis.output_markdown,
        recoveryDecision=recovery_decision,
        timeSeriesSummary=time_series_summary,
        intervals=intervals,
        execution=execution,
        tomorrowImpact=tomorrow_impact if isinstance(tomorrow_impact, str) else None,
        postRideCheckIn=_serialize_manual_entry(post_ride_checkin),
        feedback=serialize_feedback(feedback) if feedback is not None else None,
    )


def _serialize_post_flexibility_analysis(
    analysis: Analysis,
    activity_checkin: ManualEntry | None,
    feedback: Feedback | None = None,
) -> PostFlexibilityAnalysisOut:
    packet = analysis.context_packet if isinstance(analysis.context_packet, dict) else {}
    activity = packet.get("activity", {}) if isinstance(packet.get("activity", {}), dict) else {}
    heart_rate_review = (
        packet.get("heartRateReview", {})
        if isinstance(packet.get("heartRateReview", {}), dict)
        else {}
    )
    consistency = (
        packet.get("consistency", {}) if isinstance(packet.get("consistency", {}), dict) else {}
    )
    return PostFlexibilityAnalysisOut(
        id=str(analysis.id),
        activityId=str(analysis.activity_id) if analysis.activity_id else None,
        activityName=(
            activity.get("activityName") if isinstance(activity.get("activityName"), str) else None
        ),
        activityType=(
            activity.get("activityType") if isinstance(activity.get("activityType"), str) else None
        ),
        generatedAtUtc=_dt(analysis.generated_at_utc) or "",
        promptVersion=analysis.prompt_version,
        modelName=analysis.model_name,
        outputMarkdown=analysis.output_markdown,
        heartRateReview=heart_rate_review,
        consistency=consistency,
        activityCheckIn=_serialize_manual_entry(activity_checkin),
        feedback=serialize_feedback(feedback) if feedback is not None else None,
    )


def _serialize_post_strength_analysis(
    analysis: Analysis,
    activity_checkin: ManualEntry | None,
    feedback: Feedback | None = None,
) -> PostStrengthAnalysisOut:
    packet = analysis.context_packet if isinstance(analysis.context_packet, dict) else {}
    activity = packet.get("activity", {}) if isinstance(packet.get("activity", {}), dict) else {}
    heart_rate_review = (
        packet.get("heartRateReview", {})
        if isinstance(packet.get("heartRateReview", {}), dict)
        else {}
    )
    consistency = (
        packet.get("consistency", {}) if isinstance(packet.get("consistency", {}), dict) else {}
    )
    return PostStrengthAnalysisOut(
        id=str(analysis.id),
        activityId=str(analysis.activity_id) if analysis.activity_id else None,
        activityName=(
            activity.get("activityName") if isinstance(activity.get("activityName"), str) else None
        ),
        activityType=(
            activity.get("activityType") if isinstance(activity.get("activityType"), str) else None
        ),
        generatedAtUtc=_dt(analysis.generated_at_utc) or "",
        promptVersion=analysis.prompt_version,
        modelName=analysis.model_name,
        outputMarkdown=analysis.output_markdown,
        heartRateReview=heart_rate_review,
        consistency=consistency,
        activityCheckIn=_serialize_manual_entry(activity_checkin),
        feedback=serialize_feedback(feedback) if feedback is not None else None,
    )


def _serialize_post_walk_analysis(
    analysis: Analysis,
    activity_checkin: ManualEntry | None,
    feedback: Feedback | None = None,
) -> PostWalkAnalysisOut:
    packet = analysis.context_packet if isinstance(analysis.context_packet, dict) else {}
    activity = packet.get("activity", {}) if isinstance(packet.get("activity", {}), dict) else {}
    heart_rate_review = (
        packet.get("heartRateReview", {})
        if isinstance(packet.get("heartRateReview", {}), dict)
        else {}
    )
    pace_review = (
        packet.get("paceReview", {}) if isinstance(packet.get("paceReview", {}), dict) else {}
    )
    active_recovery = (
        packet.get("activeRecoveryContext", {})
        if isinstance(packet.get("activeRecoveryContext", {}), dict)
        else {}
    )
    return PostWalkAnalysisOut(
        id=str(analysis.id),
        activityId=str(analysis.activity_id) if analysis.activity_id else None,
        activityName=(
            activity.get("activityName") if isinstance(activity.get("activityName"), str) else None
        ),
        activityType=(
            activity.get("activityType") if isinstance(activity.get("activityType"), str) else None
        ),
        generatedAtUtc=_dt(analysis.generated_at_utc) or "",
        promptVersion=analysis.prompt_version,
        modelName=analysis.model_name,
        outputMarkdown=analysis.output_markdown,
        heartRateReview=heart_rate_review,
        paceReview=pace_review,
        activeRecoveryContext=active_recovery,
        activityCheckIn=_serialize_manual_entry(activity_checkin),
        feedback=serialize_feedback(feedback) if feedback is not None else None,
    )


def _serialize_daily_metric(metric: DailyMetric | None) -> DailyMetricOut | None:
    if metric is None:
        return None
    return DailyMetricOut(
        id=str(metric.id),
        userId=str(metric.user_id),
        calendarDate=metric.calendar_date.isoformat(),
        recordedAtUtc=_dt(metric.recorded_at_utc),
        readinessScore=metric.readiness_score,
        readinessLevel=metric.readiness_level,
        readinessSleepScore=metric.readiness_sleep_score,
        recoveryTimeMin=metric.recovery_time_min,
        acuteLoad=metric.acute_load,
        trainingStatus=metric.training_status,
        hrvLastNightAvgMs=metric.hrv_last_night_avg_ms,
        hrvWeeklyAvgMs=metric.hrv_weekly_avg_ms,
        hrvStatus=metric.hrv_status,
        hrvBaselineLowMs=metric.hrv_baseline_low_ms,
        hrvBaselineHighMs=metric.hrv_baseline_high_ms,
        restingHeartRateBpm=metric.resting_heart_rate_bpm,
        stressAvg=metric.stress_avg,
        bodyBatteryCharged=metric.body_battery_charged,
        bodyBatteryDrained=metric.body_battery_drained,
        bodyBatteryEnd=metric.body_battery_end,
        weightKg=metric.weight_kg,
        vo2max=metric.vo2max,
    )


def _serialize_sleep(sleep: Sleep | None) -> SleepOut | None:
    if sleep is None:
        return None
    return SleepOut(
        id=str(sleep.id),
        userId=str(sleep.user_id),
        calendarDate=sleep.calendar_date.isoformat(),
        sleepStartUtc=_dt(sleep.sleep_start_utc),
        sleepEndUtc=_dt(sleep.sleep_end_utc),
        score=sleep.score,
        ageAdjustedScore=sleep.age_adjusted_score,
        qualifier=sleep.qualifier,
        durationSec=sleep.duration_sec,
        deepSleepSec=sleep.deep_sleep_sec,
        lightSleepSec=sleep.light_sleep_sec,
        remSleepSec=sleep.rem_sleep_sec,
        awakeSleepSec=sleep.awake_sleep_sec,
        unmeasurableSleepSec=sleep.unmeasurable_sleep_sec,
        averageSpo2Pct=sleep.average_spo2_pct,
        lowestSpo2Pct=sleep.lowest_spo2_pct,
        averageRespiration=sleep.average_respiration,
        restingHeartRateBpm=sleep.resting_heart_rate_bpm,
        avgOvernightHrvMs=sleep.avg_overnight_hrv_ms,
        hrvStatus=sleep.hrv_status,
        avgSleepStress=sleep.avg_sleep_stress,
        restlessMomentsCount=sleep.restless_moments_count,
        bodyBatteryChange=sleep.body_battery_change,
        factorsJson=sleep.factors_json,
    )


def serialize_live_ride(ride: LiveRide | None) -> LiveRideOut | None:
    if ride is None:
        return None
    return LiveRideOut(
        state=ride.state,
        title=ride.title,
        durationMin=ride.duration_min,
        topPowerPct=ride.top_power_pct,
    )


def _serialize_delivery(state: DeliveryState | None) -> DeliveryStateOut | None:
    if state is None:
        return None
    return DeliveryStateOut(
        liveStatus=state.live_status,
        intervalsEventId=state.intervals_event_id,
        changed=state.changed,
        adjustment=state.adjustment,
        liveRide=serialize_live_ride(state.live_ride),
    )


def _serialize_planned_workout(
    workout: PlannedWorkout,
    adherence: ManualEntry | None,
    delivery: DeliveryState | None = None,
) -> PlannedWorkoutOut:
    return PlannedWorkoutOut(
        id=str(workout.id),
        userId=str(workout.user_id),
        planBlockId=str(workout.plan_block_id) if workout.plan_block_id else None,
        workoutDate=workout.workout_date.isoformat(),
        version=workout.version,
        title=workout.title,
        workoutType=workout.workout_type,
        status=workout.status,
        isActive=workout.is_active,
        plannedDurationMin=workout.planned_duration_min,
        intensityTarget=workout.intensity_target,
        structuredWorkout=workout.structured_workout,
        source=workout.source,
        adherence=_serialize_manual_entry(adherence),
        delivery=_serialize_delivery(delivery),
    )


def _serialize_strength_brief(result: StrengthBriefResult) -> StrengthBriefOut:
    return StrengthBriefOut(
        asOfDate=result.as_of_date.isoformat(),
        window4w=WindowStatsOut(
            sessionCount=result.window_4w.session_count,
            totalDurationMin=result.window_4w.total_duration_min,
            totalLoadProxy=result.window_4w.total_load_proxy,
            sessionsPerWeek=result.window_4w.sessions_per_week,
        ),
        window12w=WindowStatsOut(
            sessionCount=result.window_12w.session_count,
            totalDurationMin=result.window_12w.total_duration_min,
            totalLoadProxy=result.window_12w.total_load_proxy,
            sessionsPerWeek=result.window_12w.sessions_per_week,
        ),
        recentSessions=[
            StrengthSessionOut(
                activityId=str(s.activity_id),
                activityName=s.activity_name,
                activityType=s.activity_type,
                sessionDate=s.session_date.isoformat(),
                durationMin=s.duration_min,
                trainingLoad=s.training_load,
            )
            for s in result.recent_sessions
        ],
        trend=result.trend,
        trendReason=result.trend_reason,
    )


def _serialize_walking_brief(result: WalkingBriefResult) -> WalkingBriefOut:
    return WalkingBriefOut(
        asOfDate=result.as_of_date.isoformat(),
        window4w=WalkingWindowStatsOut(
            sessionCount=result.window_4w.session_count,
            totalDistanceM=result.window_4w.total_distance_m,
            totalDurationMin=result.window_4w.total_duration_min,
            sessionsPerWeek=result.window_4w.sessions_per_week,
        ),
        window12w=WalkingWindowStatsOut(
            sessionCount=result.window_12w.session_count,
            totalDistanceM=result.window_12w.total_distance_m,
            totalDurationMin=result.window_12w.total_duration_min,
            sessionsPerWeek=result.window_12w.sessions_per_week,
        ),
        recentSessions=[
            WalkingSessionOut(
                activityId=str(s.activity_id),
                activityName=s.activity_name,
                activityType=s.activity_type,
                sessionDate=s.session_date.isoformat(),
                durationMin=s.duration_min,
                distanceM=s.distance_m,
            )
            for s in result.recent_sessions
        ],
        trend=result.trend,
        trendReason=result.trend_reason,
    )


def _serialize_breathwork_brief(result: BreathworkBriefResult) -> BreathworkBriefOut:
    return BreathworkBriefOut(
        asOfDate=result.as_of_date.isoformat(),
        window4w=BreathworkWindowStatsOut(
            sessionCount=result.window_4w.session_count,
            totalDurationMin=result.window_4w.total_duration_min,
            sessionsPerWeek=result.window_4w.sessions_per_week,
        ),
        window12w=BreathworkWindowStatsOut(
            sessionCount=result.window_12w.session_count,
            totalDurationMin=result.window_12w.total_duration_min,
            sessionsPerWeek=result.window_12w.sessions_per_week,
        ),
        recentSessions=[
            BreathworkSessionOut(
                activityId=str(s.activity_id),
                activityName=s.activity_name,
                activityType=s.activity_type,
                sessionDate=s.session_date.isoformat(),
                durationMin=s.duration_min,
            )
            for s in result.recent_sessions
        ],
        trend=result.trend,
        trendReason=result.trend_reason,
    )


def _serialize_sleep_projection(result: SleepProjectionResult) -> SleepProjectionOut:
    return SleepProjectionOut(
        status=result.status,
        tone=result.tone,
        headline=result.headline,
        summary=result.summary,
        evidence=result.evidence,
        prepActions=result.prep_actions,
        protocol=result.protocol,
    )


#: Batch 144: classified ``reason`` for a ``generating`` row that was never flipped
#: to ready/failed by its background task — an orphaned generation (process restart
#: or a hung Anthropic call) resolved at read time rather than a clean failure.
STALE_GENERATING_REASON = "stale"


def _is_stale_generating(row: BriefGenerationStatus, *, now: datetime | None = None) -> bool:
    """Batch 144: has a ``generating`` row sat past the staleness threshold?

    ``updated_at`` is stamped on every ``mark_*`` (so it tracks when the row was
    last moved to ``generating``); a naive UTC datetime, matching ``now``.
    """
    return _is_past_stale_threshold(row.updated_at, now=now)


def _is_past_stale_threshold(since: datetime, *, now: datetime | None = None) -> bool:
    current = now if now is not None else datetime.now(UTC).replace(tzinfo=None)
    threshold = timedelta(minutes=settings.brief_generation_stale_after_minutes)
    return current - since > threshold


def _serialize_brief_generation(
    row: BriefGenerationStatus | None,
    *,
    has_analysis: bool,
    graded_at: datetime | None = None,
    now: datetime | None = None,
) -> BriefGenerationStatusOut | None:
    """Batch 141: a real brief on the day is authoritative — a stale
    ``generating`` / ``failed`` row never overrides a brief that exists.

    Batch 144: a ``generating`` row orphaned by a process restart or a hung
    Anthropic call is never flipped to ready/failed, so without this it reads
    ``generating`` forever (the 2026-07-21 endless-spinner class). Once it is older
    than the threshold, derive a retryable ``failed``/``stale`` state — read-time
    only, no writer/migration/scheduler (Decision #223).

    Batch 302: ``has_analysis`` means a *written* brief. A morning stored without
    one (``graded_at`` is when it was graded) is waiting for its brief, and the
    status row says whether that is still coming. A row that does not describe this
    morning — none at all, ``ready`` from an earlier brief, or a failure recorded
    before it was graded — is read from the morning's own age instead, so a process
    that died between grading and writing cannot leave the wait open-ended."""
    if has_analysis:
        return BriefGenerationStatusOut(status="ready", reason=None)
    if graded_at is not None:
        describes_this_morning = row is not None and (
            row.status == STATUS_GENERATING
            or (row.status == STATUS_FAILED and row.updated_at >= graded_at)
        )
        if not describes_this_morning:
            if _is_past_stale_threshold(graded_at, now=now):
                return BriefGenerationStatusOut(
                    status=STATUS_FAILED, reason=STALE_GENERATING_REASON
                )
            return BriefGenerationStatusOut(status=STATUS_GENERATING, reason=None)
    if row is None:
        return None
    if row.status == STATUS_GENERATING and _is_stale_generating(row, now=now):
        return BriefGenerationStatusOut(status=STATUS_FAILED, reason=STALE_GENERATING_REASON)
    return BriefGenerationStatusOut(status=row.status, reason=row.reason)


def split_stored_morning(
    stored: Analysis | None, serialized: AnalysisOut | None
) -> tuple[AnalysisOut | None, AnalysisOut | None]:
    """``(morningAnalysis, gradedMorning)`` for the latest stored morning (Batch 302).

    The row is stored when the morning is graded and its brief is written into it
    afterwards. With its brief it is ``morningAnalysis``, as it always was. Without
    one it travels as ``gradedMorning``: the colour, the notices, the plan lines and
    Today's actions, no prose. Keeping ``morningAnalysis`` to mean "a written brief"
    is what lets a cached older client read such a morning correctly, as no brief yet.

    The latest row decides. An earlier written brief does not stand in for a later
    morning whose brief failed: that later morning was graded on a newer check-in.
    """
    if stored is None or serialized is None:
        return None, None
    if brief_is_written(stored):
        return serialized, None
    return None, serialized


async def _with_live_offers(
    db: AsyncSession,
    player: CurrentUser,
    snapshot: Any,
    serialized: AnalysisOut | None,
    *,
    today: date | None = None,
) -> AnalysisOut | None:
    """The morning's move, call and week mix as the plan stands now (Batches 335 and 415).

    Home once offered "Move it to Saturday" beside "Approve & upload" for one
    session, kept both after Mark had taken both, and kept the stale offer
    all day. ``open_move_offer`` holds the one rule for when a move can still be taken, for
    today's session or a later day's. The week mix is counted from the live rows.

    Batch 415: today's call leads with the move ("Swap recommended"), so once it can no
    longer be taken the call and the plan lines read as they would without one. While it
    can be, Home's box of plan lines leaves the move out: the button under that box approves
    the easier ride. An earlier day's morning keeps the words it was given: the Sleep page
    shows them as that day's record.
    """
    morning = snapshot.morning_analysis
    if morning is None or serialized is None:
        return serialized
    day = today if today is not None else local_today(player.timezone)
    offer = await open_move_offer(
        db,
        player.id,
        morning,
        today=day,
        live_rides={
            workout_id: state.live_ride for workout_id, state in snapshot.deliveries.items()
        },
    )
    call, plan_lines = serialized.todaysCall, serialized.planAdjustments
    if offer is not None:
        plan_lines = lines_beside_move(plan_lines, todays_call(morning.context_packet))
    elif morning.subject_date == day:
        plan_lines = lines_without_move(
            plan_lines, todays_call(morning.context_packet), orders=SECOND_CHOICE_ORDERS
        )
        if call is not None and call.get("state") == STATE_SWAP_RECOMMENDED:
            call = todays_call(morning.context_packet, move_on_offer=False).to_packet()
        elif call is not None:
            call = {key: value for key, value in call.items() if key != "weekMove"}
    mix = await WeeklyMixService(db).live_packet(player, morning, offer=offer)
    return serialized.model_copy(
        update={
            "swapSuggestion": serialized.swapSuggestion if offer is not None else None,
            "todayActions": [
                action
                for action in serialized.todayActions
                if offer is not None or action.get("kind") != "apply_swap"
            ],
            "weeklyMix": mix if mix is not None else serialized.weeklyMix,
            "todaysCall": call,
            "planAdjustments": plan_lines,
        }
    )


def _tonight_advice(stored: Any) -> TonightAdviceOut | None:
    """A morning's stored advice for tonight (Batch 320), or ``None``."""

    if not isinstance(stored, dict):
        return None
    try:
        return TonightAdviceOut(
            key=str(stored["key"]),
            reason=str(stored["reason"]),
            line=str(stored["line"]),
            evidence=str(stored["evidence"]),
        )
    except KeyError:
        return None


async def _tonight_advice_check_in(
    db: AsyncSession, user_id: uuid.UUID, subject_date: date, entry: Any
) -> TonightAdviceCheckInOut | None:
    """Last night's advice, from yesterday's latest stored morning, and his answer.

    Only yesterday's: advice from a morning further back is not "last night's".
    """

    given_on = subject_date - timedelta(days=1)
    advice = Analysis.context_packet["tonightAdvice"]
    row = (
        await db.execute(
            select(advice.label("advice"))
            .where(
                Analysis.user_id == user_id,
                Analysis.analysis_type == "morning",
                Analysis.subject_date == given_on,
            )
            .order_by(desc(Analysis.generated_at_utc), desc(Analysis.created_at))
            .limit(1)
        )
    ).first()
    stored = _tonight_advice(row.advice if row is not None else None)
    if stored is None:
        return None
    feedback = getattr(entry, "tonight_advice_feedback_json", None)
    answer = (
        str(feedback.get("answer"))
        if isinstance(feedback, dict)
        and feedback.get("givenOn") == given_on.isoformat()
        and feedback.get("answer") in FOLLOW_ANSWERS
        else None
    )
    return TonightAdviceCheckInOut(
        givenOn=given_on.isoformat(), key=stored.key, line=stored.line, answer=answer
    )


async def build_envelope(player: CurrentUser, snapshot: Any, db: AsyncSession) -> DailyLoopEnvelope:
    """Turn one daily-loop snapshot into the envelope the app reads."""
    feedback_map = snapshot.feedback
    morning = snapshot.morning_analysis
    stored_morning = _serialize_analysis(
        morning,
        feedback_map.get(morning.id) if morning else None,
        in_plan_week=(
            await _in_plan_week(db, player.id, morning.subject_date)
            if morning is not None and needs_plan_week(morning.context_packet)
            else None
        ),
    )
    stored_morning = await _with_live_offers(db, player, snapshot, stored_morning)
    morning_analysis, graded_morning = split_stored_morning(
        snapshot.morning_analysis, stored_morning
    )
    brief_generation = _serialize_brief_generation(
        await BriefGenerationStatusService(db).get(player.id, snapshot.subject_date),
        has_analysis=morning_analysis is not None,
        graded_at=(
            snapshot.morning_analysis.generated_at_utc if graded_morning is not None else None
        ),
    )
    fresh_temperature = (
        snapshot.latest_temperature
        if is_hive_temperature_fresh(
            snapshot.latest_temperature.captured_at_utc if snapshot.latest_temperature else None
        )
        else None
    )
    planned_workouts = [
        _serialize_planned_workout(
            workout,
            snapshot.adherence_entries.get(workout.id),
            snapshot.deliveries.get(workout.id),
        )
        for workout in snapshot.planned_workouts
    ]
    analysed_activity_ids = {
        analysis.activity_id
        for analysis in (
            *snapshot.post_workout_analyses,
            *snapshot.post_flexibility_analyses,
            *snapshot.post_strength_analyses,
            *snapshot.post_walk_analyses,
        )
        if analysis.activity_id is not None
    }
    pending_post_activities = []
    waiting = [
        (activity, kind)
        for activity in snapshot.activities
        if (kind := post_activity_kind(activity)) is not None
        and activity.id not in analysed_activity_ids
    ]
    # Batch 414: a waiting session goes with the planned one the plan link will give it, so a
    # second ride waits on its own instead of on the session the first has done. A walk is
    # never on a plan row here.
    day = (
        await load_day(db, user_id=player.id, subject_date=snapshot.subject_date)
        if waiting
        else None
    )
    for activity, kind in waiting:
        match = day.match_for(activity.id) if day is not None and kind != "walk" else None
        matched_workout = (
            match.workout if match is not None and match.workout.status != "skipped" else None
        )
        pending_post_activities.append(
            PendingPostActivityOut(
                activityId=str(activity.id),
                activityName=activity.activity_name,
                activityType=activity.activity_type,
                activityKind=kind,
                plannedWorkoutId=(str(matched_workout.id) if matched_workout else None),
                startUtc=_dt(activity.start_utc) or "",
                durationMin=(round(activity.duration_sec / 60) if activity.duration_sec else None),
                checkIn=_serialize_manual_entry(snapshot.post_ride_checkins.get(activity.id)),
            )
        )
    thermal_review = stored_morning.thermalReview if stored_morning is not None else {}
    fresh_temperature_c = (
        round(float(fresh_temperature.temperature_c), 1) if fresh_temperature else None
    )
    try:
        fan_states = await asyncio.to_thread(
            _read_fans,
            auto_enabled=player.fan_auto_enabled,
            timezone_name=player.timezone,
            fresh_temperature_c=fresh_temperature_c,
        )
    except (DreoCredentialsError, DreoConnectionError, DreoFanError) as exc:
        log.warning("daily loop fan inventory unavailable", error=str(exc))
        fan_states = _fallback_fans(
            auto_enabled=player.fan_auto_enabled,
            timezone_name=player.timezone,
            fresh_temperature_c=fresh_temperature_c,
        )
    projection_build = await SleepProjectionContextService(db).build_from_snapshot(
        player,
        snapshot,
    )
    sleep_projection = projection_build.projection
    drivers_report = projection_build.drivers_report
    experiment_loop = ExperimentLoopService(db)
    current_assignment = await experiment_loop.current_assignment(
        player.id,
        as_of=snapshot.subject_date,
    )
    chronic_suggestions = await ChronicPatternSuggestionService(db).suggestions(
        player,
        as_of=snapshot.subject_date,
        driver_outcomes=drivers_report.outcomes,
        sleep_protocol=snapshot.sleep_protocol,
        standing_habits=snapshot.standing_habits,
        rem_rotation=rotation_from_assignment(current_assignment),
    )
    # Showing a current-week REM action is the act of issuing it. Persist that
    # exact rendered selection before returning the card; historical reads must
    # never manufacture an assignment that Mark was not actually shown then.
    if current_assignment is None and snapshot.subject_date == local_today(player.timezone):
        selected_rotation = next(
            (
                item.rotation
                for item in chronic_suggestions.items
                if item.metric_key == "rem_sleep_pct" and item.rotation is not None
            ),
            None,
        )
        if selected_rotation is not None:
            current_assignment = await experiment_loop.ensure_assignment(
                player,
                as_of=snapshot.subject_date,
                actions=list(selected_rotation.actions),
                rotation=selected_rotation,
                commit=True,
            )
            chronic_suggestions = await ChronicPatternSuggestionService(db).suggestions(
                player,
                as_of=snapshot.subject_date,
                driver_outcomes=drivers_report.outcomes,
                sleep_protocol=snapshot.sleep_protocol,
                standing_habits=snapshot.standing_habits,
                rem_rotation=rotation_from_assignment(current_assignment),
            )
    rem_check_in = await experiment_loop.rem_check_in_packet(
        player,
        wake_date=snapshot.subject_date,
        manual_entry=snapshot.manual_entry,
    )
    # Batch 320: this morning's advice for tonight, and last night's to answer.
    tonight = (
        _tonight_advice(morning.context_packet.get("tonightAdvice"))
        if morning is not None and isinstance(morning.context_packet, dict)
        else None
    )
    tonight_check_in = await _tonight_advice_check_in(
        db, player.id, snapshot.subject_date, snapshot.manual_entry
    )
    return DailyLoopEnvelope(
        data=DailyLoopData(
            subjectDate=snapshot.subject_date.isoformat(),
            timezone=player.timezone,
            loopState=LoopStateOut(
                dayPhase=snapshot.loop_state.day_phase,
                blockPhase=snapshot.loop_state.block_phase,
                nextAction=snapshot.loop_state.next_action,
                atBlockBoundary=snapshot.loop_state.at_block_boundary,
            ),
            holiday=HolidayStateOut(
                isActive=snapshot.active_holiday_window is not None,
                awayTonight=snapshot.overnight_away_window is not None,
                activeWindow=(
                    ActiveHolidayWindowOut(
                        startDate=snapshot.active_holiday_window.start_date.isoformat(),
                        endDate=snapshot.active_holiday_window.end_date.isoformat(),
                    )
                    if snapshot.active_holiday_window is not None
                    else None
                ),
            ),
            hostedTtsConsent=player.hosted_tts_consent,
            morningAnalysis=morning_analysis,
            gradedMorning=graded_morning,
            briefGeneration=brief_generation,
            dailyMetrics=_serialize_daily_metric(snapshot.daily_metric),
            sleep=_serialize_sleep(snapshot.sleep),
            manualEntry=_serialize_manual_entry(snapshot.manual_entry),
            postWorkoutAnalyses=[
                _serialize_post_workout_analysis(
                    analysis,
                    snapshot.post_ride_checkins.get(analysis.activity_id)
                    if analysis.activity_id
                    else None,
                    feedback_map.get(analysis.id),
                )
                for analysis in snapshot.post_workout_analyses
            ],
            postFlexibilityAnalyses=[
                _serialize_post_flexibility_analysis(
                    analysis,
                    snapshot.post_ride_checkins.get(analysis.activity_id)
                    if analysis.activity_id
                    else None,
                    feedback_map.get(analysis.id),
                )
                for analysis in snapshot.post_flexibility_analyses
            ],
            postStrengthAnalyses=[
                _serialize_post_strength_analysis(
                    analysis,
                    snapshot.post_ride_checkins.get(analysis.activity_id)
                    if analysis.activity_id
                    else None,
                    feedback_map.get(analysis.id),
                )
                for analysis in snapshot.post_strength_analyses
            ],
            postWalkAnalyses=[
                _serialize_post_walk_analysis(
                    analysis,
                    snapshot.post_ride_checkins.get(analysis.activity_id)
                    if analysis.activity_id
                    else None,
                    feedback_map.get(analysis.id),
                )
                for analysis in snapshot.post_walk_analyses
            ],
            pendingPostWorkoutActivities=pending_post_activities,
            plannedWorkouts=planned_workouts,
            thermalState=ThermalStateOut(
                latestTemperatureC=(fresh_temperature.temperature_c if fresh_temperature else None),
                targetTemperatureC=(
                    fresh_temperature.target_temperature_c if fresh_temperature else None
                ),
                capturedAtUtc=(
                    _dt(snapshot.latest_temperature.captured_at_utc)
                    if snapshot.latest_temperature
                    else None
                ),
                overnightLowC=(snapshot.weather.overnight_low_c if snapshot.weather else None),
                overnightWindMaxMph=snapshot.weather.overnight_wind_max_mph
                if snapshot.weather
                else None,
                overnightWindGustMph=(
                    snapshot.weather.overnight_wind_gust_mph if snapshot.weather else None
                ),
                overnightWindDirectionDeg=(
                    snapshot.weather.overnight_wind_direction_deg if snapshot.weather else None
                ),
                overnightRelativeHumidityMeanPct=(
                    snapshot.weather.overnight_relative_humidity_mean_pct
                    if snapshot.weather
                    else None
                ),
                thermalReview=thermal_review,
                fans=fan_states,
            ),
            sleepProjection=_serialize_sleep_projection(sleep_projection),
            chronicSuggestions=ChronicSuggestionsOut(**chronic_suggestions.to_dict()),
            remInterventionCheckIn=(
                RemInterventionCheckInOut(**rem_check_in) if rem_check_in is not None else None
            ),
            tonightAdvice=tonight,
            tonightAdviceCheckIn=tonight_check_in,
            dataQualityWarnings=[
                DataQualityWarningOut(
                    id=warning["id"],
                    summary=warning["summary"],
                    reason=warning["reason"],
                    status=warning["status"],
                    detail=warning["detail"] or None,
                )
                for warning in snapshot.data_quality_warnings
            ],
            planLoaded=await _in_plan_week(db, player.id, snapshot.subject_date),
            nextPlan=await _next_plan(
                db,
                player.id,
                snapshot.subject_date,
                at_block_boundary=snapshot.loop_state.at_block_boundary,
            ),
            zwiftRail=await _zwift_rail(db, player.timezone),
            ftpTest=await _ftp_test(db, player.id, snapshot.subject_date),
            medicinesQuestion=await medicines_question_due(
                db, player, local_today(player.timezone)
            ),
            strengthBrief=_serialize_strength_brief(snapshot.strength_brief),
            walkingBrief=_serialize_walking_brief(snapshot.walking_brief),
            breathworkBrief=_serialize_breathwork_brief(snapshot.breathwork_brief),
        ),
        meta=ApiMeta(generatedAtUtc=_generated_at()),
        errors=[],
    )

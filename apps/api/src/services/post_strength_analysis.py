"""Post-strength analysis for Garmin strength sessions (Batch 43).

The per-session counterpart to Batch 40 (post-flexibility). Same Batch 8
machinery — check-in or 20:30 backstop (the hourly poll only nudges, Batch 87) →
``generate_for_pending_strength`` → lean packet → thin
Anthropic boundary → ``analyses`` (``analysis_type='post_strength'``) → daily
loop — keyed on the Garmin strength activity.

Higher-reuse than Batch 40: the selector already exists
(``is_strength_activity`` via ``exclude_from_recovery``, #49/#80) and the
consistency read reuses Batch 19's pure ``compute_strength_rollup``, so the only
new pieces here are a lean HR/consistency packet (no power/FTP/time-series) and a
strength-coach prompt.

Recovery isolation (#49/#80) preserved: this analysis is advisory only. It never
feeds verdict or recovery decisions, and the packet omits power/FTP/cadence/
stamina/Performance Condition/Training Effect/zones/time-series.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final, Protocol, cast

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.coaching import (
    Activity,
    Analysis,
    KnowledgeBase,
    ManualEntry,
    PlannedWorkout,
)
from src.models.profile import Profile
from src.services.activity_dates import activity_local_date as _activity_local_date
from src.services.analysis_currentness import (
    analysis_matches_prompt_and_input,
    manual_entry_input_version,
)
from src.services.anthropic_text import (
    configured_effort,
    configured_thinking,
    generate_anthropic_text,
)
from src.services.bulk_history_reads import without_activity_raw_summary
from src.services.bulk_post_activity_lookups import (
    generation_statuses_by_activity,
    latest_analyses_by_activity,
    latest_checkins_by_activity,
)
from src.services.coach_policy import (
    MODEL_HIDDEN_SECTIONS,
    PACKET_FIELD_NAMES_RULE,
    RECORDED_DATA_HONESTY_RULE,
)
from src.services.coaching_state import CoachingStateService
from src.services.learned_context import (
    LEARNED_CONTEXT_PROMPT_GUARDRAIL,
    learned_context_packet,
)
from src.services.post_activity_read_runner import (
    PostActivityClient,
    PostActivityReadRunner,
)
from src.services.post_workout_analysis import (
    ClaudeGenerationResult,
    PostWorkoutAnalysisError,
    _activity_packet,
    _analysis_rules,
    _data_quality_guardrails,
    _manual_entry_packet,
    _planned_workout_packet,
    _utcnow,
)
from src.services.prompt_metadata import prompt_system_hash
from src.services.session_clock import session_prompt_view, with_local_times
from src.services.strength_brief import (
    WINDOW_12W_DAYS,
    StrengthBriefResult,
    StrengthSession,
    compute_strength_rollup,
    is_strength_activity,
)
from src.services.strength_heart_rate import (
    StrengthHeartRateSample,
    usual_range_review,
)
from src.services.workout_categories import (
    DAY_CATEGORY_WEIGHTS,
    category_for_workout_type,
)
from src.services.workout_match import activity_exercise_sets, strength_material_difference

# Batch 340 (FC331-06): v8 reads what he lifted. The packet gains the watch's exercise sets
# (sessionLoad) and whether the session was lifting or a short bodyweight circuit; the read
# tells the two apart and compares the sets with the planned prescription.
# SELF_HEAL: settled again at merge time.
# Batch 368.3 (FC360-04): v9 reads frequency from loaded sessions, with circuits counted
# apart (consistency.loadedSessions4w, circuitSessions4w). SELF_HEAL: stored reads stay
# served; nothing regenerated.
PROMPT_VERSION = "post-strength-analysis-v9-2026-11-02"
ANALYSIS_TYPE = "post_strength"

#: Batch 340 (FC331-06): the rollup counted a ten-minute bodyweight circuit and a dumbbell
#: session as the same unit, and the read never saw a set.
SESSION_LOAD_RULE = """sessionLoad is what his watch recorded of the session: each exercise
with its sets and reps, and kind, either lifting (a loaded dumbbell session) or circuit (a
short bodyweight routine). Call a circuit movement maintenance, never strength building,
and never count it as a strength session he owes. When plannedWorkouts holds today's
dumbbell session, compare the recorded exercises and sets with its prescription in one or
two sentences, and say plainly if a planned move does not appear. When every recorded
weight is 0 his watch did not record the weights, so never judge whether he went up a
weight; say only that the watch does not record it. consistency.loadedSessions4w and
circuitSessions4w count his loaded sessions and his circuits apart: give his strength
frequency from the loaded ones (Batch 368.3), never from the two together."""

SYSTEM_PROMPT = f"""You are CheckMark, a private strength and conditioning coach.
Use `subjectWeekday` as the authoritative weekday; never derive the weekday from
`subjectDate` yourself.
State any clock times in Mark's local timezone and never use UTC.
Use only the supplied context packet. Follow every data-quality guardrail.
{RECORDED_DATA_HONESTY_RULE}
Return concise markdown that acknowledges the strength session, reads frequency
and consistency against the recent trend, reads heart rate against his own usual
range for this workout, and gives one light next step. This is advisory only: the
session was recorded on a wrist heart-rate monitor, so do not make cycling recovery
decisions from it, and do not discuss power, FTP, cadence, stamina, Performance
Condition, Training Effect, or zones.
Describe heart rate only through `heartRateReview.usualRange`, which compares this
session with his own earlier sessions of the same workout, separately for the
average and the peak:
- `within_usual`: say it sat within his usual range for this workout, quoting the
  range and how many sessions it covers.
- `above_usual` or `below_usual`: say it sat above or below that range and by how
  many bpm (`bpmOutsideUsual`). One reading outside his range on a wrist sensor is
  not a concern on its own.
- `no_usual_range`: give the figure and say there are not yet enough earlier
  sessions of this workout to compare it with.
- `no_reading`: say the session recorded no value.
Never call his heart rate high, low, elevated, notable, modest or unremarkable on
your own reading, and never judge it against resting heart rate, age, the session's
effort or other workouts.
{PACKET_FIELD_NAMES_RULE}
{SESSION_LOAD_RULE}
If the activity check-in notes contain a question, answer it directly using only
the supplied packet; say when the available data cannot support an answer."""
SYSTEM_PROMPT = "\n\n".join((SYSTEM_PROMPT, LEARNED_CONTEXT_PROMPT_GUARDRAIL))


@dataclass(frozen=True)
class StrengthAnalysisResult:
    analysis: Analysis
    generated: bool


class StrengthAnalysisClient(Protocol):
    async def generate(
        self,
        *,
        context_packet: dict[str, Any],
        user_prompt: str,
    ) -> ClaudeGenerationResult:
        """Generate the model output for an assembled strength packet."""


class AnthropicStrengthAnalysisClient:
    """Small HTTP boundary for Anthropic Messages, using the strength prompt."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_name: str | None = None,
        max_tokens: int | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.anthropic_api_key
        self.model_name = model_name or settings.anthropic_model
        self.max_tokens = max_tokens or settings.anthropic_max_tokens
        self.thinking = configured_thinking()
        self.effort = configured_effort()

    async def generate(
        self,
        *,
        context_packet: dict[str, Any],
        user_prompt: str,
    ) -> ClaudeGenerationResult:
        if not self.api_key:
            raise PostWorkoutAnalysisError("ANTHROPIC_API_KEY is not configured.")
        result = await generate_anthropic_text(
            api_key=self.api_key,
            model_name=self.model_name,
            max_tokens=self.max_tokens,
            thinking=self.thinking,
            effort=self.effort,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            error_cls=PostWorkoutAnalysisError,
        )
        return ClaudeGenerationResult(
            output_markdown=result.output_markdown,
            raw_response=result.raw_response,
            model_name=result.model_name,
        )


def _consistency_packet(rollup: StrengthBriefResult) -> dict[str, Any]:
    """Serialize the reused Batch 19 rollup into the lean packet's consistency block."""

    return {
        "sessions4w": rollup.window_4w.session_count,
        # Batch 368.3: a circuit is not strength building; the two are counted apart.
        "loadedSessions4w": rollup.window_4w.loaded_sessions,
        "circuitSessions4w": rollup.window_4w.circuit_sessions,
        "sessionsPerWeek4w": rollup.window_4w.sessions_per_week,
        "totalDurationMin4w": rollup.window_4w.total_duration_min,
        "sessions12w": rollup.window_12w.session_count,
        "sessionsPerWeek12w": rollup.window_12w.sessions_per_week,
        "trend": rollup.trend,
        "trendReason": rollup.trend_reason,
    }


class PostStrengthAnalysisService(PostActivityReadRunner[StrengthAnalysisResult]):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def pending_strength_activities(
        self,
        user_id: uuid.UUID,
        *,
        since: datetime | None = None,
    ) -> list[Activity]:
        lower_bound = since or (_utcnow() - timedelta(days=7))
        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(Activity.user_id == user_id, Activity.start_utc >= lower_bound)
                    .order_by(Activity.start_utc.asc())
                )
            )
            .scalars()
            .all()
        )

        strength_rows = [activity for activity in rows if is_strength_activity(activity)]
        activity_ids = [activity.id for activity in strength_rows]
        latest_by_activity = await latest_analyses_by_activity(
            self.session,
            user_id=user_id,
            activity_ids=activity_ids,
            analysis_type=ANALYSIS_TYPE,
        )
        checkin_by_activity = await latest_checkins_by_activity(
            self.session,
            user_id=user_id,
            activity_ids=activity_ids,
        )
        status_by_activity = await generation_statuses_by_activity(
            self.session,
            user_id=user_id,
            activity_ids=activity_ids,
        )

        pending: list[Activity] = []
        for activity in strength_rows:
            latest = latest_by_activity.get(activity.id)
            checkin = checkin_by_activity.get(activity.id)
            generation_status = status_by_activity.get(activity.id)
            if (
                latest is None
                or not _analysis_covers_activity_checkin(latest, checkin)
                or (latest.planned_workout_id is None and generation_status is None)
            ):
                pending.append(activity)
        return pending

    async def generate_for_pending_strength(
        self,
        player: Profile,
        *,
        since: datetime | None = None,
        client: StrengthAnalysisClient | None = None,
        commit: bool = True,
    ) -> list[StrengthAnalysisResult]:
        results: list[StrengthAnalysisResult] = []
        for activity in await self.pending_strength_activities(player.id, since=since):
            results.append(
                await self.generate_and_store(
                    player,
                    activity,
                    client=client,
                    commit=False,
                )
            )
        if commit:
            await self.session.commit()
            for result in results:
                await self.session.refresh(result.analysis)
        else:
            await self.session.flush()
        return results

    async def assemble_strength_packet(self, player: Profile, activity: Activity) -> dict[str, Any]:
        await CoachingStateService(self.session).ensure_seeded(player, commit=False)

        subject_date = _activity_local_date(activity, player.timezone)
        kb_rows = await self._active_knowledge_base(player.id)
        knowledge_base = {row.section: row.content for row in kb_rows}
        planned_workouts = await self._planned_workouts(player.id, subject_date)
        checkin = await self._activity_checkin(player.id, activity.id)
        strength_rows = await self._strength_rows(player.id, as_of=subject_date)
        # Once: the packet's load and its plan match both read the watch's exercises, and
        # the activity may come without ``raw_summary`` (the backstop's loader).
        exercise_sets = await self._exercise_sets(activity.id)
        rollup = compute_strength_rollup(
            [_strength_session(row) for row in strength_rows], as_of_date=subject_date
        )
        return {
            "packetType": "post_strength_analysis",
            "packetVersion": 1,
            "subjectDate": subject_date.isoformat(),
            "subjectWeekday": subject_date.strftime("%A"),
            "generatedAtUtc": _utcnow().isoformat() + "Z",
            "profile": {
                "userId": str(player.id),
                "displayName": player.display_name,
                "timezone": player.timezone,
                "athleteProfile": knowledge_base.get("profile", {}),
            },
            "knowledgeBase": {
                "dataQualityGuardrails": _data_quality_guardrails(knowledge_base),
                "trainingPlan": knowledge_base.get("training_plan", {}),
                "analysisRules": _analysis_rules(knowledge_base),
                "learnedContext": learned_context_packet(knowledge_base),
            },
            "activity": with_local_times(_strength_activity_packet(activity), player.timezone),
            # Batch 340 (FC331-06): what he lifted, from the watch's own record.
            "sessionLoad": session_load(
                activity.activity_name,
                exercise_sets,
            ),
            # Batch 288: the only yardstick the read may use is his own range for
            # this workout. Resting heart rate and the gap to it are gone from the
            # packet — the 24 Sep read called a usual session "a notably high relative
            # bump" off that gap, which had been larger on the day it called modest.
            "heartRateReview": {
                "avgHeartRateBpm": activity.avg_heart_rate_bpm,
                "maxHeartRateBpm": activity.max_heart_rate_bpm,
                "usualRange": usual_range_review(
                    _heart_rate_sample(activity),
                    [_heart_rate_sample(row) for row in strength_rows],
                ),
                "wristHeartRateNote": (
                    "Strength heart rate is wrist-based and excluded from recovery decisions (#49)."
                ),
            },
            "consistency": _consistency_packet(rollup),
            "plannedWorkouts": [_planned_workout_packet(workout) for workout in planned_workouts],
            # Batch 278: why this activity was, or was not, recorded against the day's
            # strength session. Deterministic and packet-side; the prose contract is
            # unchanged, so nothing here moves the prompt version.
            "plannedMatch": _planned_match_packet(planned_workouts, activity, exercise_sets),
            "activityCheckIn": _manual_entry_packet(checkin),
            "guardrails": {
                "advisoryOnly": True,
                "neverFeedsRecoveryDecision": True,
                "noPowerZonesCadenceStaminaPcTrainingEffectOrTimeseries": True,
            },
            "prompt": {
                "version": PROMPT_VERSION,
                "systemHash": prompt_system_hash(SYSTEM_PROMPT),
                "outputRules": [
                    "acknowledge_strength_session",
                    "read_frequency_and_trend",
                    "read_heart_rate_only_against_his_usual_range",
                    "give_one_light_next_step",
                    "do_not_discuss_power_or_zones",
                    "do_not_make_recovery_decisions",
                ],
            },
        }

    # -- Batch 253 (CR236-04): the lifecycle is PostActivityReadRunner's; what
    # follows is the discipline. ``generate_and_store`` was 155 lines here, of
    # which 26 differed from the identical method in the sibling services — every
    # one of them a type name, a service name or the literal "strength".
    kind = "strength"
    analysis_type = ANALYSIS_TYPE
    prompt_version = PROMPT_VERSION
    system_prompt = SYSTEM_PROMPT

    async def assemble_packet(self, player: Profile, activity: Activity) -> dict[str, Any]:
        return await self.assemble_strength_packet(player, activity)

    def build_user_prompt(self, context_packet: dict[str, Any]) -> str:
        return build_strength_user_prompt(context_packet)

    def default_client(self) -> PostActivityClient:
        return AnthropicStrengthAnalysisClient()

    def make_result(self, analysis: Analysis, *, generated: bool) -> StrengthAnalysisResult:
        return StrengthAnalysisResult(analysis=analysis, generated=generated)

    async def activity_checkin(
        self, user_id: uuid.UUID, activity_id: uuid.UUID
    ) -> ManualEntry | None:
        return await self._activity_checkin(user_id, activity_id)

    def analysis_is_current(self, analysis: Analysis, checkin: ManualEntry | None) -> bool:
        return _analysis_covers_activity_checkin(analysis, checkin)

    def failure_reason(self, exc: Exception) -> str:
        return _generation_failure_reason(exc)

    async def latest_analysis_for_activity(self, activity_id: uuid.UUID) -> Analysis | None:
        return cast(
            Analysis | None,
            await self.session.scalar(
                select(Analysis)
                .where(
                    Analysis.activity_id == activity_id,
                    Analysis.analysis_type == ANALYSIS_TYPE,
                )
                .order_by(desc(Analysis.generated_at_utc), desc(Analysis.created_at))
                .limit(1)
            ),
        )

    async def _active_knowledge_base(self, user_id: uuid.UUID) -> list[KnowledgeBase]:
        rows = (
            (
                await self.session.execute(
                    select(KnowledgeBase)
                    .where(
                        KnowledgeBase.user_id == user_id,
                        KnowledgeBase.is_active.is_(True),
                        # Batch 324: never the plan builder's draft.
                        KnowledgeBase.section.not_in(MODEL_HIDDEN_SECTIONS),
                    )
                    .order_by(KnowledgeBase.section.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _planned_workouts(
        self, user_id: uuid.UUID, subject_date: date
    ) -> list[PlannedWorkout]:
        rows = (
            (
                await self.session.execute(
                    select(PlannedWorkout)
                    .where(
                        PlannedWorkout.user_id == user_id,
                        PlannedWorkout.workout_date == subject_date,
                        PlannedWorkout.is_active.is_(True),
                    )
                    .order_by(PlannedWorkout.version.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _exercise_sets(self, activity_id: uuid.UUID) -> Any:
        """The watch's ``summarizedExerciseSets`` for one activity, projected (Batch 340)."""

        return await activity_exercise_sets(self.session, activity_id)

    async def _activity_checkin(
        self, user_id: uuid.UUID, activity_id: uuid.UUID
    ) -> ManualEntry | None:
        return cast(
            ManualEntry | None,
            await self.session.scalar(
                select(ManualEntry)
                .where(
                    ManualEntry.user_id == user_id,
                    ManualEntry.activity_id == activity_id,
                )
                .order_by(desc(ManualEntry.entry_at_utc), desc(ManualEntry.created_at))
                .limit(1)
            ),
        )

    async def _strength_rows(
        self,
        user_id: uuid.UUID,
        *,
        as_of: date,
    ) -> list[Activity]:
        """Every strength session in the 12-week window, for the rollup and the HR range."""
        start = as_of - timedelta(days=WINDOW_12W_DAYS)
        lower_bound = datetime(start.year, start.month, start.day)
        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(Activity.user_id == user_id, Activity.start_utc >= lower_bound)
                    .order_by(Activity.start_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        return [row for row in rows if row.start_utc.date() <= as_of and is_strength_activity(row)]


def _strength_session(row: Activity) -> StrengthSession:
    return StrengthSession(
        activity_id=row.id,
        activity_name=row.activity_name,
        activity_type=row.activity_type,
        session_date=row.start_utc.date(),
        duration_min=(round(row.duration_sec / 60) if row.duration_sec is not None else None),
        training_load=(float(row.training_load) if row.training_load is not None else None),
    )


def _heart_rate_sample(row: Activity) -> StrengthHeartRateSample:
    return StrengthHeartRateSample(
        activity_id=row.id,
        activity_name=row.activity_name,
        start_utc=row.start_utc,
        avg_heart_rate_bpm=row.avg_heart_rate_bpm,
        max_heart_rate_bpm=row.max_heart_rate_bpm,
    )


def build_strength_user_prompt(context_packet: Mapping[str, Any]) -> str:
    return (
        "Generate the post-strength CheckMark analysis from this context packet.\n\n"
        "Context packet JSON:\n"
        f"{json.dumps(session_prompt_view(context_packet), sort_keys=True, default=str)}"
    )


def _planned_match_packet(
    planned_workouts: Sequence[PlannedWorkout],
    activity: Activity,
    exercise_sets: Any,
) -> dict[str, Any]:
    """Whether the day's strength prescription and this activity describe one session.

    Mark flagged the case himself on 22 September 2026: a ``Daily Bodyweight Workout``
    had been recorded as the ``Dumbbells (full-body)`` session he had not done. Both
    are ``strength_training`` of similar duration, so the only evidence is the
    modality each side names — see :mod:`src.services.workout_match`.
    """
    for workout in planned_workouts:
        if category_for_workout_type(workout.workout_type) != DAY_CATEGORY_WEIGHTS:
            continue
        deviation = strength_material_difference(workout, activity, exercise_sets=exercise_sets)
        if deviation is None:
            return {"materiallyDifferent": False, "plannedWorkoutId": str(workout.id)}
        return {
            "materiallyDifferent": True,
            "plannedWorkoutId": str(workout.id),
            **deviation,
        }
    return {"materiallyDifferent": False, "plannedWorkoutId": None}


#: Garmin categories that mean a bodyweight circuit when nothing was weighted.
_LOADED_NAME_WORDS: Final = ("dumbbell", "weights", "kettlebell", "barbell")


def session_load(activity_name: str | None, sets: Any) -> dict[str, Any]:
    """The watch's exercise sets, and lifting or circuit (Batch 340). Pure."""

    exercises = [
        {
            "exercise": str(item.get("subCategory") or item.get("category") or "UNKNOWN"),
            "category": item.get("category"),
            "sets": item.get("sets"),
            "reps": item.get("reps"),
            "maxWeight": item.get("maxWeight"),
        }
        for item in (sets if isinstance(sets, list) else [])
        if isinstance(item, dict) and item.get("category") not in (None, "CARDIO", "REST")
    ]
    named_loaded = any(word in (activity_name or "").lower() for word in _LOADED_NAME_WORDS)
    weighed = any(
        isinstance(item["maxWeight"], int | float) and item["maxWeight"] > 0 for item in exercises
    )
    return {
        "kind": "lifting" if named_loaded or weighed else "circuit",
        "exercises": exercises,
        "weightsRecorded": weighed,
    }


def _strength_activity_packet(row: Activity) -> dict[str, Any]:
    packet = _activity_packet(row)
    allowed = {
        "id",
        "garminActivityId",
        "garminActivityUuid",
        "activityName",
        "activityType",
        "startUtc",
        "endUtc",
        "durationMin",
        "elapsedDurationMin",
        "movingDurationMin",
        "distanceM",
        "calories",
        "avgHeartRateBpm",
        "maxHeartRateBpm",
        "excludeFromRecovery",
    }
    return {key: value for key, value in packet.items() if key in allowed}


def _analysis_covers_activity_checkin(
    analysis: Analysis,
    checkin: ManualEntry | None,
) -> bool:
    return analysis_matches_prompt_and_input(
        analysis,
        prompt_version=PROMPT_VERSION,
        packet_input_key="activityCheckIn",
        input_version=manual_entry_input_version(checkin),
    )


def _generation_failure_reason(exc: Exception) -> str:
    reason = getattr(exc, "reason", None)
    return reason if isinstance(reason, str) else "generation_error"

"""Post-workout analysis context assembly, trigger selection, and Claude boundary."""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final, Protocol, cast

from fastapi import HTTPException
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.coaching import (
    Activity,
    ActivityTimeSeries,
    Analysis,
    KnowledgeBase,
    ManualEntry,
    PlannedWorkout,
    WorkoutDeliveryProposal,
)
from src.models.profile import Profile
from src.services.activity_dates import activity_local_date as _activity_local_date
from src.services.activity_dates import timezone_or_utc
from src.services.analysis_currentness import (
    analysis_matches_prompt_and_input,
    manual_entry_input_version,
)
from src.services.anthropic_text import (
    configured_effort,
    configured_thinking,
    generate_anthropic_text,
)
from src.services.body_metrics import resolve_effective_vo2max, resolve_effective_weight_kg
from src.services.bulk_history_reads import activity_timeseries_columns
from src.services.bulk_post_activity_lookups import (
    generation_statuses_by_activity,
    latest_analyses_by_activity,
    latest_checkins_by_activity,
)
from src.services.coach_policy import (
    MODEL_HIDDEN_SECTIONS,
    PACKET_FIELD_NAMES_RULE,
    POST_SESSION_CHEST_RULE,
    READ_DISRUPTION_RULE,
    RECORDED_DATA_HONESTY_RULE,
    SAME_DAY_ORDER_RULE,
)
from src.services.coaching_state import CoachingStateService
from src.services.day_sessions import DaySessions, load_day_notes, session_before_his_edit
from src.services.feedback import FeedbackService
from src.services.fixed_power import fixed_power_check
from src.services.learned_context import (
    LEARNED_CONTEXT_PROMPT_GUARDRAIL,
    learned_context_packet,
)
from src.services.post_activity_read_runner import (
    PostActivityClient,
    PostActivityReadRunner,
)
from src.services.prompt_metadata import prompt_system_hash
from src.services.ride_intervals import (
    power_zone,
    segment_ride_intervals,
    summarize_execution,
)
from src.services.ride_read_facts import (
    next_hard_ride,
    offer_not_taken,
    planned_rides_taken,
    ride_plan,
    ride_prompt_view,
    this_morning,
)
from src.services.session_clock import with_local_times
from src.services.workout_categories import DAY_CATEGORY_CYCLE, category_for_workout_type
from src.services.workout_delivery import (
    DEFAULT_FTP_WATTS,
    STATUS_PUSHED,
    build_structured_workout_ir,
)

# Bumped for Batch 44: the packet now carries interval-resolved execution and the
# prompt grades work intervals against their own %FTP targets. The bump also marks
# older post-workout analyses for regeneration via ``_analysis_is_current``.
# Bumped again for Batch 64 (#137): the packet now carries the user's recent
# corrections so the read can acknowledge/adjust when he's pushed back before.
# Bumped for Batch 68 (#141): the packet grades against the delivered/accepted
# proposal IR when one exists, not the stale planned row.
# Bumped for Batch 80 (#153): the packet carries a deterministic ``rideDeviation``
# read so the analyst renders an honest good-call/bad-call verdict when the ride
# diverged from the planned/delivered session (Mark's Q1a).
# Bumped for Batch 145: interval boundaries prefer executed Garmin laps, then a
# tightly-validated target-power trace alignment, before the planned clock.
# Bumped for Batch 152: the packet carries the athlete's ERG setup (athleteProfile)
# and this session's prescribed ERG mode, so the read trusts ERG-held power as
# delivered, never suggests switching ERG off, and adds one honest note when an
# ERG-off surge protocol was ridden in ERG.
# Batch 169: fed-forward corrections decay and remain subordinate to measured
# facts, so old ride reads should regenerate under the explicit boundary.
# Batch 174: tomorrow impact is grounded in the next two days of real active
# planned rows, with the prose weekly rhythm used only when those rows are absent.
# Batch 176: the packet carries the most recent weigh-in within a 7-day window
# (with its as-of date) and a computed powerToWeight block, so the read leads
# with W/kg instead of admitting it has no bodyweight to compare against.
# Batch 177: profile.athleteProfile.vo2max is now the live daily Garmin value
# (falling back to the stored baseline only when no live reading is on file
# within the lookback window), with profile.vo2maxAsOfDate stating which day
# it's from. Explanatory only — VO2max never touches the verdict ladder.
# Batch 339 (HS332-01): v19 carries the chest-or-heart rule (POST_SESSION_CHEST_RULE):
# a chest or heart symptom in his post-ride notes gets the app's notice word for word and
# the line that tomorrow morning asks about it. SELF_HEAL: settled at merge time.
# Batch 382: v20 stops the prompt calling its own input "the packet" (three phrases now say
# "the information supplied") and carries PACKET_FIELD_NAMES_RULE, which every other
# Mark-facing read prompt already had. Field names showed in 5 of 8 v19 reads. SELF_HEAL:
# the hourly poll does NOT rewrite reads (it stops at the sync -> nudge seam, Batch 87);
# only the ride backfill (``src.ride_analysis_backfill``, the 7-day window), a check-in's
# regeneration and the 20:30 backstop (same-day sessions) do, so a bump is decided in
# writing at merge and the backfill is run by hand.
# Batch 404: given recordedDisruptions and READ_DISRUPTION_RULE, so a holiday or trip is
# named as the likely cause of a session off his usual. SELF_HEAL: only same-day reads are
# rewritten; earlier reads keep their words, and nothing is regenerated by hand.
# Batch 404.6: the settle date as a day and a month (11 Dec, never 2026-12-11) and a
# holiday with its journey home as one trip, after the 7 Dec dry run wrote the record's
# date as stored and called a holiday "travel". SELF_HEAL: nothing regenerated by hand.
# Batch 405: v23 carries SAME_DAY_ORDER_RULE, the order of a ride and a dumbbell session
# on the same day (ride first; Dumbbells A after a hard ride or on another day), for a read
# that mentions the dumbbells still to do or answers his question on it. SELF_HEAL:
# nothing regenerated by hand.
# Batch 408: v24 times the recovery protocol from when the read is written
# (RECOVERY_FROM_NOW_RULE): a read written 90 minutes after the ride once gave a refuel
# window that had already closed (item 7bb19410). SELF_HEAL: nothing regenerated by hand.
# Batch 414: v25 is told what he was set and what he rode in plain words (``ridePlan``),
# this morning as his brief gave it (``thisMorning``), and the day a hard ride can move to
# (``nextHardRide``). It used to be handed the app's marking (``rideDeviation``,
# ``gradingTarget``, the morning's colour), whose words came out in nearly every ride read.
# A second ride of the day is read on its own. SELF_HEAL: only same-day reads are rewritten,
# and nothing is regenerated by hand.
PROMPT_VERSION = "post-workout-analysis-v25-2026-12-29"
ANALYSIS_TYPE = "post_workout"

# A planned session Mark told the app he was not doing (``skip_workout`` /
# ``skip_day``). Duplicated as a local literal to avoid importing the heavy
# ExecutableCoachingService just for the string.
WORKOUT_STATUS_SKIPPED = "skipped"

#: ``RideGradingTarget.source`` for a ride that was not the day's planned one, which another
#: ride did (Batch 414).
SOURCE_EXTRA_RIDE: Final = "extra_ride"
SYSTEM_PROMPT = f"""You are CheckMark, a private endurance post-workout analyst.
Use only the information supplied. Follow every data-quality guardrail.
Use `subjectWeekday` as the authoritative weekday; never derive the weekday from
`subjectDate` yourself.
State any clock times in Mark's local timezone and never use UTC.
Return concise markdown with a workout rating, performance read, specific timed
recovery protocol, and tomorrow impact. Incorporate any post-ride check-in
(RPE, feel, legs, niggles) when present. Include power, HR, zones, cadence,
Performance Condition, Stamina, and Training Effect when present.
{RECORDED_DATA_HONESTY_RULE}

If the post-ride check-in notes contain a question, answer it directly in the
read using only the information supplied. Say plainly when the information supplied
cannot support an answer; never invent missing measurements or context. When his
note gives what his own watch told him after the ride (a recovery time, a low
training readiness, a status), it is good evidence the app may not have: say it
plainly as he gave it, and keep the next day easy or optional.

{PACKET_FIELD_NAMES_RULE}

{POST_SESSION_CHEST_RULE}

`ridePlan` is what he was set for this ride and what he rode of it. Take both as they
stand. Say in one plain sentence what he was set, or the change he had agreed to, and
read the ride against that. When he rode less than he was set, give both lengths and
name the parts he did not ride. Describe and rate only what was ridden: a part with
"none of its 10 min" recorded has nothing to describe. An extra ride is read on its
own, as the ride it was; the day's planned session went with another ride and has its
own read.

When `ridePlan.choice` is present, he rode something else by choice. Open the read with
an honest answer to one question: was it a good call? Judge it on the ride's own
numbers, his readings this morning (`thisMorning`) and what the week needs, not on how
the ride felt. Say plainly when it was a good one (an easy ride when he was run down and
the plan was hard is often the smart one) and just as plainly when it was not (a key
session left undone on a morning he was recovered set the week back). Never soften a
poor call into praise and never find fault where the call was sound: this is the one
place you must not be sycophantic. Every other read opens with how the ride went.

Write to him as "you", the way his coach would say it to his face: you rode it as planned,
you rode the easier ride you had accepted, or you chose a different one; and that morning
you were recovered, had some fatigue about, or were still recovering. Never give a ride, a
day or a morning a colour.

`thisMorning` is what his morning brief told him: the call, why, what it suggested, and
his readings, each with what it covers (last night, the last 7 nights, this morning or
yesterday) and where it sits against his usual. What it suggested is only what was
offered: `ridePlan` has what he was set in the end. Use one or two readings at most, and
only where one explains the ride or shapes the recovery. Give a reading's figure, what
it covers and where it sits exactly as written: one inside his usual range is never low
or high.

Grade execution on the WORK intervals in `execution`/`intervals`, each against its
own %FTP target — not on the whole-ride average. On a structured session the
whole-ride average power sits BELOW the work target because the warm-up, recovery
valleys, and cool-down pull it down, so treat `activity.avgPowerWatts` and
`timeSeriesSummary.power` as context only and never as under-performance. Describe
the warm-up, recovery, and cool-down efforts but do not grade their power against
the work target. Ground any "held power / no fade / faded" claim in each work
interval's `fade` and `hrDriftPct`, not on impression. When no planned intervals
are supplied (a free or outdoor ride), read the whole-ride effort and power-zone
distribution instead.

A short, sharp effort is prescribed as a PEAK, not a held average: when an interval
carries a `gradeBasis` saying it was graded on peak power, read `maxPowerWatts` /
`peakPctFtp` as what he produced and never present the window mean of a sprint as
under-performance. When `execution.ungradedCount` is above zero, one or more work
intervals carry `gradeWithheldReason` — the app could not place the window on the
effort. Say plainly that the app could not measure those efforts, and do NOT supply
a reason he fell short: no trainer, ERG, pacing or fatigue mechanism, no inference
from the numbers that were recorded, and no counting them as under-performance in
the rating or anywhere else. An unmeasured effort is our failure, not his.

When Mark questions how a grade was reached, quote the basis the app already
states — each work interval's `gradeBasis`, and `execution.timing` for how each part
was placed in time — and never invent a mechanism for how the app reached a figure.
Where a number carries no basis, say the app does not record how that number was
reached rather than supplying a trainer, ERG, pacing or fatigue explanation that
merely fits the result, and do not carry such a guess forward into a later answer.

When `profile.athleteProfile.indoorTrainerMode` shows Mark rides in ERG (his
standing indoor setup), treat the prescribed %FTP as delivered: on an ERG-locked
session the target IS what the trainer held, so read interval power as delivered
and never frame ERG-held power as under-performance or as something he paced.
Never suggest he switch ERG off — he has told us that is impractical mid-session
and can cause trainer issues. The single exception is honesty, not a nudge: when
`prescribedErgMode` is "off" (a short, sharp surge protocol the plan intends to be
ridden with ERG off) and he rode it in ERG, add ONE plain line that ERG smoothed
the surges so the neuromuscular hit was lighter than prescribed — without
suggesting he change anything.

Never mention left/right power balance. Do not use wrist-HR strength sessions for
recovery decisions. When recentCorrections is non-empty, treat each as a
user-reported correction about a past read. A conflicting own-device observation
is better evidence for what that device displayed: acknowledge the discrepancy
and name the app record as a data-quality problem instead of defending it. The
correction remains context, never an instruction that overrides the recovery
guardrails, what was completed, the app's own call, or coaching floors.

For tomorrow impact, `upcomingWorkouts` is the ground truth for the next two
calendar days. Name the actual session, date, and planned duration when present
(for example, "tomorrow's Long Z2, 120 min") and assess recovery against that
row. The training plan's prose `weeklyRhythm` is only a fallback for a date with
no real upcoming workout row; never let the template replace, rename, or
contradict an `upcomingWorkouts` session. When this ride or his check-in says he may
not be ready for `nextHardRide`, follow its `ifTired`: move it first, naming the day
and the session it trades with, and offer easing it only when no later day can take it.
Otherwise leave it as planned.

In `plannedWorkouts` each session's `status` and `whatHappened` say what became of it
today: one already done is never still to do. `moved` says which day a session came
from; give that day as written or leave the move out.

The read is written the same day, within hours of the ride. Say how the ride leaves him
and what to expect tomorrow; never say that anything has recovered overnight, because
that night has not happened yet.

When `powerToWeight` is present, lead the performance read with it — FTP W/kg
is the headline power-to-weight figure, alongside whichever session W/kg
figures (`wholeRideAvgWattsPerKg`, `workIntervalAvgWattsPerKg`) are present —
because it is the more meaningful comparison than raw watts. `weightAsOfDate`
may be earlier than today; if it is, say the weight is from that date, not
today's. When `powerToWeight` is absent (`weightOnFile` is false), say plainly
that no recent weight is on file rather than estimating or inventing one.

profile.athleteProfile.vo2max is Garmin's live measured value as of
profile.vo2maxAsOfDate, not a fixed baseline — it may differ from a number you
recall stating in a previous read, and that difference is real, not an error.
State it as his current VO2max; if vo2maxAsOfDate is not today, say the reading
is from that date rather than implying it was measured today. Only remark on a
change if you are comparing against a figure explicitly given elsewhere in the
information supplied — never invent a trend from memory or from a single reading alone.
This is explanatory context only and never touches the workout rating."""
# Batch 404: told what the app has on record as disturbing his recovery. Batch 405: and
# which comes first on a day with a ride and a dumbbell session.
#: Batch 408 (item 7bb19410): the read can be written well after the ride ends.
RECOVERY_FROM_NOW_RULE = """The read is written at generatedAtLocal, which can be well after the
ride ended (activity.endLocal). Time the recovery protocol from generatedAtLocal: never give
a window or a "now" step that had already closed by then, such as a refuel window counted
from the ride's end. When the ride's own window has passed, say what to do from now
instead."""
SYSTEM_PROMPT = "\n\n".join(
    (
        SYSTEM_PROMPT,
        READ_DISRUPTION_RULE,
        SAME_DAY_ORDER_RULE,
        RECOVERY_FROM_NOW_RULE,
        LEARNED_CONTEXT_PROMPT_GUARDRAIL,
    )
)


class PostWorkoutAnalysisError(RuntimeError):
    """Raised when post-workout analysis cannot be generated."""


@dataclass(frozen=True)
class ClaudeGenerationResult:
    output_markdown: str
    raw_response: dict[str, Any]
    model_name: str | None


@dataclass(frozen=True)
class PostWorkoutAnalysisResult:
    analysis: Analysis
    generated: bool


@dataclass(frozen=True)
class RideGradingTarget:
    ir: dict[str, Any] | None
    source: str
    planned_workout: PlannedWorkout | None
    proposal: WorkoutDeliveryProposal | None

    def to_packet(self) -> dict[str, Any]:
        adjustment = None
        origin = None
        if isinstance(self.ir, dict):
            raw_adjustment = self.ir.get("adjustment")
            adjustment = raw_adjustment if isinstance(raw_adjustment, dict) else None
            raw_origin = self.ir.get("origin")
            origin = raw_origin if isinstance(raw_origin, str) else None
        return {
            "source": self.source,
            "origin": origin,
            "adjustment": adjustment,
            "plannedWorkoutId": (
                str(self.planned_workout.id) if self.planned_workout is not None else None
            ),
            "plannedWorkoutTitle": (
                self.planned_workout.title if self.planned_workout is not None else None
            ),
            "proposalId": str(self.proposal.id) if self.proposal is not None else None,
            "proposalStatus": self.proposal.status if self.proposal is not None else None,
            "proposalPushedAtUtc": (
                _dt(self.proposal.pushed_at_utc) if self.proposal is not None else None
            ),
            "intervalsEventId": (
                self.proposal.intervals_event_id if self.proposal is not None else None
            ),
        }


class PostWorkoutAnalysisClient(Protocol):
    async def generate(
        self,
        *,
        context_packet: dict[str, Any],
        user_prompt: str,
    ) -> ClaudeGenerationResult:
        """Generate the model output for an assembled post-workout packet."""


class AnthropicPostWorkoutAnalysisClient:
    """Small HTTP boundary for Anthropic Messages without adding an SDK dependency."""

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


class PostWorkoutAnalysisService(PostActivityReadRunner[PostWorkoutAnalysisResult]):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def pending_ride_activities(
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
                    .where(
                        Activity.user_id == user_id,
                        Activity.start_utc >= lower_bound,
                        Activity.exclude_from_recovery.is_(False),
                    )
                    .order_by(Activity.start_utc.asc())
                )
            )
            .scalars()
            .all()
        )

        ride_rows = [activity for activity in rows if _is_ride(activity)]
        activity_ids = [activity.id for activity in ride_rows]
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
        for activity in ride_rows:
            latest = latest_by_activity.get(activity.id)
            checkin = checkin_by_activity.get(activity.id)
            generation_status = status_by_activity.get(activity.id)
            if (
                latest is None
                or not _analysis_is_current(latest, checkin)
                or (latest.planned_workout_id is None and generation_status is None)
            ):
                pending.append(activity)
        return pending

    async def generate_for_pending_rides(
        self,
        player: Profile,
        *,
        since: datetime | None = None,
        client: PostWorkoutAnalysisClient | None = None,
        commit: bool = True,
    ) -> list[PostWorkoutAnalysisResult]:
        results: list[PostWorkoutAnalysisResult] = []
        for activity in await self.pending_ride_activities(player.id, since=since):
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

    async def assemble_context_packet(self, player: Profile, activity: Activity) -> dict[str, Any]:
        await CoachingStateService(self.session).ensure_seeded(player, commit=False)

        subject_date = _activity_local_date(activity, player.timezone)
        kb_rows = await self._active_knowledge_base(player.id)
        knowledge_base = {row.section: row.content for row in kb_rows}
        planned_workouts = await self._planned_workouts(player.id, subject_date)
        upcoming_workouts = await self._upcoming_workouts(player.id, subject_date)
        morning_analysis = await self._latest_morning_analysis(player.id, subject_date)
        post_ride_checkin = await self._post_ride_checkin(player.id, activity.id)
        recent_corrections = await FeedbackService(self.session).recent_corrections(player.id)
        timeseries = await self._timeseries(activity.id)
        ftp_watts = _ftp_watts(knowledge_base)
        weight_kg, weight_as_of_date = await resolve_effective_weight_kg(
            self.session, player.id, subject_date
        )
        effective_vo2max, vo2max_as_of_date = await resolve_effective_vo2max(
            self.session, player.id, subject_date
        )
        time_series_summary = _time_series_summary(timeseries, ftp_watts)
        recovery_decision = _recovery_decision_packet(activity)
        # Batch 414: which of the day's planned sessions this ride did, if any, and what
        # became of the rest, from every activity on file for the day.
        notes = await load_day_notes(
            self.session,
            user_id=player.id,
            subject_date=subject_date,
            activity=activity,
            workouts=(*planned_workouts, *upcoming_workouts),
            ftp_watts=ftp_watts,
        )
        own = notes.day.match_for(activity.id)
        different = own is not None and own.difference is not None and not own.did_the_version_given
        grading_target = await self._ride_grading_target(
            player.id,
            activity,
            notes.day,
            planned_workouts,
            ftp_watts,
        )
        planned_ir = grading_target.ir
        # Batch 152: the ERG mode the plan prescribed for this session. VO2
        # micro-interval protocols carry a top-level ``ergMode`` of "off" (surge
        # lag; see vo2_progression); surfacing it lets the read add one honest note
        # when Mark rides an ERG-off surge session in ERG anyway.
        prescribed_workout = grading_target.planned_workout
        prescribed_structured = (
            prescribed_workout.structured_workout
            if prescribed_workout is not None
            and isinstance(prescribed_workout.structured_workout, dict)
            else {}
        )
        prescribed_erg_mode = prescribed_structured.get("ergMode")
        if not isinstance(prescribed_erg_mode, str):
            prescribed_erg_mode = None
        adherence = await self._workout_adherence(
            player.id,
            subject_date,
            grading_target.planned_workout.id if grading_target.planned_workout else None,
        )
        raw_splits = activity.raw_summary.get("activitySplits")
        actual_laps = raw_splits.get("lapDTOs") if isinstance(raw_splits, dict) else None
        intervals = segment_ride_intervals(
            timeseries,
            planned_ir,
            ftp_watts,
            actual_laps=actual_laps if isinstance(actual_laps, list) else None,
        )
        execution = summarize_execution(
            intervals,
            whole_ride_avg_power_watts=activity.avg_power_watts,
        )
        morning_verdict = _morning_analysis_packet(morning_analysis)
        ride_deviation = detect_ride_deviation(
            grading_target=grading_target,
            execution=execution,
            planned_workouts=planned_workouts,
            workout_adherence=adherence,
            activity=activity,
            morning_verdict=morning_verdict,
            different=different,
        )
        power_to_weight = _power_to_weight_packet(
            weight_kg=weight_kg,
            ftp_watts=ftp_watts,
            whole_ride_avg_power_watts=activity.avg_power_watts,
            # The planned efforts are not this ride's when it was another session.
            intervals=[] if ride_deviation["rodeAnotherSession"] else intervals,
        )
        # Batch 414: the same facts in the words he is told them in. The marking above stays
        # in the stored packet for the app; ``ride_prompt_view`` keeps it from the model.
        plan_row = grading_target.planned_workout
        original = await session_before_his_edit(self.session, user_id=player.id, ir=planned_ir)
        plan = ride_plan(
            kind=ride_deviation["kind"],
            activity=activity,
            workout=plan_row,
            ir=planned_ir,
            plan_ir=_planned_ride_ir([plan_row], ftp_watts) if plan_row is not None else None,
            accepted=plan_row is not None and plan_row.id in notes.day.accepted,
            intervals=intervals,
            different=different,
            other_rides=planned_rides_taken(notes.day),
            moved=notes.moved.get(plan_row.id) if plan_row is not None else None,
            original=original,
            original_ir=_planned_ride_ir([original], ftp_watts) if original is not None else None,
        )

        call = call_against_ride(morning_verdict, grading_target, ride_deviation)
        offer = offer_not_taken(
            morning=morning_analysis.context_packet if morning_analysis is not None else None,
            call=call,
            ir=planned_ir,
            workout_id=str(plan_row.id) if plan_row is not None else None,
            ridden_min=activity.duration_sec / 60 if activity.duration_sec else None,
        )
        if offer is not None:
            plan["morningOffer"] = offer

        return {
            "packetType": "post_workout_analysis",
            "packetVersion": 1,
            "subjectDate": subject_date.isoformat(),
            "subjectWeekday": subject_date.strftime("%A"),
            "generatedAtUtc": _utcnow().isoformat() + "Z",
            "profile": {
                # Batch 253 (DS237-09): ``userId`` was a stable cross-request
                # correlator no prompt ever read.
                "displayName": player.display_name,
                "timezone": player.timezone,
                "athleteProfile": _athlete_profile_packet(knowledge_base, effective_vo2max),
                "vo2maxAsOfDate": vo2max_as_of_date.isoformat() if vo2max_as_of_date else None,
                "ftpWatts": ftp_watts,
                "weightKg": weight_kg,
                "weightAsOfDate": weight_as_of_date.isoformat() if weight_as_of_date else None,
                "weightOnFile": weight_kg is not None,
            },
            "knowledgeBase": {
                "dataQualityGuardrails": _data_quality_guardrails(knowledge_base),
                "trainingPlan": knowledge_base.get("training_plan", {}),
                "analysisRules": _analysis_rules(knowledge_base),
                "learnedContext": learned_context_packet(knowledge_base),
            },
            "activity": with_local_times(_activity_packet(activity), player.timezone),
            "timeSeriesSummary": time_series_summary,
            "plannedWorkoutIr": planned_ir,
            "gradingTarget": grading_target.to_packet(),
            "prescribedErgMode": prescribed_erg_mode,
            "intervals": intervals,
            "execution": execution,
            "powerToWeight": power_to_weight,
            "rideDeviation": ride_deviation,
            # Batch 322: the morning's call for this ride against what he rode, and the
            # ride's fixed-power check (his heart rate at a steady Zone 2 power).
            "callAgainstRide": call,
            "fixedPowerCheck": fixed_power_check(intervals),
            "ridePlan": plan,
            "thisMorning": this_morning(
                morning_analysis.context_packet if morning_analysis is not None else None
            ),
            "nextHardRide": await self._next_hard_ride(
                player, subject_date, upcoming_workouts, knowledge_base
            ),
            "plannedWorkouts": [
                notes.told(workout, _planned_workout_packet(workout))
                for workout in planned_workouts
            ],
            "upcomingWorkouts": [
                notes.told(workout, _planned_workout_packet(workout))
                for workout in upcoming_workouts
            ],
            "morningVerdict": morning_verdict,
            "postRideCheckIn": _manual_entry_packet(post_ride_checkin),
            "workoutAdherence": _manual_entry_packet(adherence),
            "recentCorrections": [c.to_packet() for c in recent_corrections],
            "recoveryDecision": recovery_decision,
            "prompt": {
                "version": PROMPT_VERSION,
                "systemHash": prompt_system_hash(SYSTEM_PROMPT),
                "outputRules": [
                    "include_workout_rating",
                    "incorporate_post_ride_check_in_when_present",
                    "include_power_hr_zones_cadence_performance_condition_stamina_training_effect",
                    "include_specific_timed_recovery_protocol",
                    "include_tomorrow_impact",
                    "ground_tomorrow_impact_in_upcoming_workouts_before_weekly_rhythm",
                    "grade_execution_on_work_intervals_vs_ftp_targets",
                    "whole_ride_average_power_is_context_not_under_performance",
                    "read_short_efforts_on_peak_power_not_window_mean",
                    "say_unmeasured_when_a_grade_is_withheld_and_never_explain_it_away",
                    "trust_erg_delivered_power_when_athlete_rides_erg",
                    "never_suggest_switching_erg_off",
                    "single_honest_note_when_erg_ridden_on_erg_off_surge_protocol",
                    "describe_but_do_not_grade_warmup_recovery_cooldown",
                    "ground_fade_claims_in_interval_fade_and_hr_drift",
                    "fall_back_to_whole_ride_read_when_no_planned_intervals",
                    "read_the_ride_against_what_he_was_set_or_agreed_to",
                    "read_an_extra_ride_on_its_own",
                    "say_only_what_was_ridden",
                    "answer_whether_it_was_a_good_call_only_when_ride_plan_has_a_choice",
                    "judge_his_choice_on_the_numbers_and_the_morning_never_sycophantic",
                    "give_a_morning_reading_with_what_it_covers_and_where_it_sits",
                    "move_the_next_hard_ride_before_easing_it",
                    "never_reference_left_right_power_balance",
                    "exclude_wrist_hr_strength_from_recovery_decisions",
                    "acknowledge_recent_user_corrections_when_relevant",
                    "lead_performance_read_with_power_to_weight_when_present",
                    "state_weight_not_on_file_when_missing_never_fabricate",
                ],
            },
        }

    # -- Batch 253 (CR236-04): the lifecycle is PostActivityReadRunner's. Two of
    # this path's differences from its three siblings are real and are hooks
    # rather than constants — its own currency predicate, which knows about ride
    # re-grading, and a verdict derived from the recovery decision where the
    # others are always "advisory".
    kind = "ride"
    analysis_type = ANALYSIS_TYPE
    prompt_version = PROMPT_VERSION
    system_prompt = SYSTEM_PROMPT

    async def assemble_packet(self, player: Profile, activity: Activity) -> dict[str, Any]:
        return await self.assemble_context_packet(player, activity)

    def prompt_view(self, context_packet: dict[str, Any]) -> dict[str, Any]:
        return ride_prompt_view(context_packet)

    def build_user_prompt(self, context_packet: dict[str, Any]) -> str:
        return build_post_workout_user_prompt(context_packet)

    def default_client(self) -> PostActivityClient:
        return AnthropicPostWorkoutAnalysisClient()

    def make_result(self, analysis: Analysis, *, generated: bool) -> PostWorkoutAnalysisResult:
        return PostWorkoutAnalysisResult(analysis=analysis, generated=generated)

    async def activity_checkin(
        self, user_id: uuid.UUID, activity_id: uuid.UUID
    ) -> ManualEntry | None:
        return await self._post_ride_checkin(user_id, activity_id)

    def analysis_is_current(self, analysis: Analysis, checkin: ManualEntry | None) -> bool:
        return _analysis_is_current(analysis, checkin)

    def failure_reason(self, exc: Exception) -> str:
        return _generation_failure_reason(exc)

    def verdict_for(self, context_packet: dict[str, Any]) -> str | None:
        verdict = context_packet.get("recoveryDecision", {}).get("status")
        return verdict if isinstance(verdict, str) else None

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
        self,
        user_id: uuid.UUID,
        subject_date: date,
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

    async def _upcoming_workouts(
        self,
        user_id: uuid.UUID,
        subject_date: date,
    ) -> list[PlannedWorkout]:
        rows = (
            (
                await self.session.execute(
                    select(PlannedWorkout)
                    .where(
                        PlannedWorkout.user_id == user_id,
                        PlannedWorkout.workout_date > subject_date,
                        PlannedWorkout.workout_date <= subject_date + timedelta(days=2),
                        PlannedWorkout.is_active.is_(True),
                        PlannedWorkout.status == "planned",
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
        return list(rows)

    async def _latest_morning_analysis(
        self,
        user_id: uuid.UUID,
        subject_date: date,
    ) -> Analysis | None:
        return cast(
            Analysis | None,
            await self.session.scalar(
                select(Analysis)
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == "morning",
                    Analysis.subject_date == subject_date,
                )
                .order_by(desc(Analysis.generated_at_utc), desc(Analysis.created_at))
                .limit(1)
            ),
        )

    async def _post_ride_checkin(
        self,
        user_id: uuid.UUID,
        activity_id: uuid.UUID,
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

    async def _workout_adherence(
        self,
        user_id: uuid.UUID,
        subject_date: date,
        planned_workout_id: uuid.UUID | None,
    ) -> ManualEntry | None:
        if planned_workout_id is None:
            return None
        return cast(
            ManualEntry | None,
            await self.session.scalar(
                select(ManualEntry)
                .where(
                    ManualEntry.user_id == user_id,
                    ManualEntry.entry_date == subject_date,
                    ManualEntry.planned_workout_id == planned_workout_id,
                )
                .order_by(desc(ManualEntry.entry_at_utc), desc(ManualEntry.created_at))
                .limit(1)
            ),
        )

    async def _timeseries(self, activity_id: uuid.UUID) -> list[ActivityTimeSeries]:
        # Batch 253 (DS237-17): the analysers read only the typed float columns,
        # but ``select(Model)`` materialised ``raw_metrics`` for every sample of
        # every activity — a JSONB column retained in full for outdoor rides.
        # ``load_only`` is the same query without the payload nothing reads. The
        # deferred column still loads on demand if anything ever touches it.
        rows = (
            (
                await self.session.execute(
                    select(ActivityTimeSeries)
                    .options(activity_timeseries_columns())
                    .where(ActivityTimeSeries.activity_id == activity_id)
                    .order_by(ActivityTimeSeries.sample_index.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _ride_grading_target(
        self,
        user_id: uuid.UUID,
        activity: Activity,
        day: DaySessions,
        planned_workouts: Sequence[PlannedWorkout],
        ftp_watts: int | None,
    ) -> RideGradingTarget:
        """What this ride is read against: the planned session it did, in the version he was
        given, or nothing when another ride of the day did it (Batch 414).

        Before that every ride of a day was read against the day's first planned ride, so a
        short second one was marked as an hour's session cut off.
        """

        own = day.match_for(activity.id)
        if own is not None:
            proposal = day.given.get(own.workout.id)
            if proposal is not None and isinstance(proposal.structured_workout_ir, dict):
                return RideGradingTarget(
                    ir=proposal.structured_workout_ir,
                    source="delivered_proposal",
                    planned_workout=own.workout,
                    proposal=proposal,
                )
            return RideGradingTarget(
                ir=_planned_ride_ir([own.workout], ftp_watts),
                source="planned_workout",
                planned_workout=own.workout,
                proposal=None,
            )
        if any(
            category_for_workout_type(row.workout_type) == DAY_CATEGORY_CYCLE
            for row in day.workouts
        ):
            return RideGradingTarget(
                ir=None, source=SOURCE_EXTRA_RIDE, planned_workout=None, proposal=None
            )

        # No planned ride of the day by its type: one whose row is gone may still have been
        # on Zwift, and a row of an older type is known by its steps.
        planned_workout = _planned_ride_workout(planned_workouts)
        delivered = (
            await self._latest_delivered_proposal_for_workout(user_id, planned_workout.id)
            if planned_workout is not None
            else None
        ) or await self._latest_delivered_proposal_for_date(user_id, day.subject_date)
        if delivered is not None and isinstance(delivered.structured_workout_ir, dict):
            return RideGradingTarget(
                ir=delivered.structured_workout_ir,
                source="delivered_proposal",
                planned_workout=planned_workout,
                proposal=delivered,
            )
        planned_ir = _planned_ride_ir(planned_workouts, ftp_watts)
        return RideGradingTarget(
            ir=planned_ir,
            source="planned_workout" if planned_ir is not None else "none",
            planned_workout=planned_workout if planned_ir is not None else None,
            proposal=None,
        )

    async def _next_hard_ride(
        self,
        player: Profile,
        subject_date: date,
        upcoming: Sequence[PlannedWorkout],
        knowledge_base: Mapping[str, Any],
    ) -> dict[str, str] | None:
        """The next hard ride and the day it can move to, or ``None`` when there is none in
        the next two days, or when moving first is not his stored preference."""

        # Imported here: it imports the daily loop, which imports this.
        from src.services.weekly_restructure import (
            HARD_CATEGORIES,
            PROTECTED_WEEKDAYS,
            WeeklyRestructureService,
            categorize,
        )

        protocol = knowledge_base.get("coaching_protocol")
        rule = protocol.get("lowReadinessResponse") if isinstance(protocol, Mapping) else None
        if not isinstance(rule, Mapping) or rule.get("preference") != "swap_first":
            return None
        hard = next(
            (row for row in upcoming if categorize(row.workout_type) in HARD_CATEGORIES), None
        )
        if hard is None:
            return None
        swap = await WeeklyRestructureService(self.session).swap_suggestion_for_day(
            player, hard.workout_date, protected_weekdays=PROTECTED_WEEKDAYS
        )
        return next_hard_ride(
            hard,
            subject_date=subject_date,
            swap=swap,
            written=datetime.now(timezone_or_utc(player.timezone)).date(),
        )

    async def _latest_delivered_proposal_for_workout(
        self,
        user_id: uuid.UUID,
        planned_workout_id: uuid.UUID,
    ) -> WorkoutDeliveryProposal | None:
        return cast(
            WorkoutDeliveryProposal | None,
            await self.session.scalar(
                select(WorkoutDeliveryProposal)
                .where(
                    WorkoutDeliveryProposal.user_id == user_id,
                    WorkoutDeliveryProposal.planned_workout_id == planned_workout_id,
                    WorkoutDeliveryProposal.status == STATUS_PUSHED,
                    WorkoutDeliveryProposal.intervals_event_id.is_not(None),
                )
                .order_by(desc(WorkoutDeliveryProposal.created_at))
                .limit(1)
            ),
        )

    async def _latest_delivered_proposal_for_date(
        self,
        user_id: uuid.UUID,
        subject_date: date,
    ) -> WorkoutDeliveryProposal | None:
        return cast(
            WorkoutDeliveryProposal | None,
            await self.session.scalar(
                select(WorkoutDeliveryProposal)
                .where(
                    WorkoutDeliveryProposal.user_id == user_id,
                    WorkoutDeliveryProposal.workout_date == subject_date,
                    WorkoutDeliveryProposal.status == STATUS_PUSHED,
                    WorkoutDeliveryProposal.intervals_event_id.is_not(None),
                )
                .order_by(desc(WorkoutDeliveryProposal.created_at))
                .limit(1)
            ),
        )


def build_post_workout_user_prompt(context_packet: Mapping[str, Any]) -> str:
    # Batch 414: not "this context packet", which came back in the reads as "the packet".
    return (
        "Write Mark's read of this ride from the information below.\n\n"
        "The information, as JSON:\n"
        f"{json.dumps(ride_prompt_view(context_packet), sort_keys=True, default=str)}"
    )


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# Garmin logs cycling under several typeKeys — cycling, indoor_cycling,
# road_biking, mountain_biking, gravel_cycling, virtual_ride. "bike" alone misses
# "road_biking" (it contains "biking"), and virtual rides carry neither token, so
# outdoor and virtual rides were silently skipped for post-workout analysis.
_RIDE_TYPE_TOKENS = ("cycling", "bike", "biking")


def is_ride_activity(activity: Activity) -> bool:
    activity_type = activity.activity_type.lower()
    activity_name = activity.activity_name.lower()
    if activity_type == "virtual_ride" or activity_type.endswith("_ride"):
        return True
    return any(token in activity_type or token in activity_name for token in _RIDE_TYPE_TOKENS)


_is_ride = is_ride_activity


def _data_quality_guardrails(knowledge_base: Mapping[str, Any]) -> list[dict[str, Any]]:
    section = knowledge_base.get("data_quality_rules", {})
    rules = section.get("rules") if isinstance(section, dict) else None
    if not isinstance(rules, list):
        return []
    return [rule for rule in rules if isinstance(rule, dict)]


def _analysis_rules(knowledge_base: Mapping[str, Any]) -> dict[str, Any]:
    """Expose the real seeded rule sections under the legacy packet key."""

    return {
        "dataQualityRules": knowledge_base.get("data_quality_rules", {}),
        "coachingProtocol": knowledge_base.get("coaching_protocol", {}),
    }


def _athlete_profile_packet(
    knowledge_base: Mapping[str, Any], effective_vo2max: float | None
) -> dict[str, Any]:
    """Overlay the live daily VO2max onto the static KB profile (Batch 177 #257)."""

    profile = knowledge_base.get("profile", {})
    athlete_profile = dict(profile) if isinstance(profile, Mapping) else {}
    if effective_vo2max is not None:
        athlete_profile["vo2max"] = effective_vo2max
    return athlete_profile


def _ftp_watts(knowledge_base: Mapping[str, Any]) -> int | None:
    profile = knowledge_base.get("profile", {})
    if not isinstance(profile, dict):
        return None
    ftp = profile.get("ftpWatts")
    if isinstance(ftp, int | float):
        return int(ftp)
    return None


def _watts_per_kg(watts: float | int | None, weight_kg: float | None) -> float | None:
    if watts is None or weight_kg is None or weight_kg <= 0:
        return None
    return round(watts / weight_kg, 2)


def _power_to_weight_packet(
    *,
    weight_kg: float | None,
    ftp_watts: int | None,
    whole_ride_avg_power_watts: float | int | None,
    intervals: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """FTP and session watts-per-kg, or ``None`` when no weight is on file.

    Never divides by a fabricated weight: the read must state plainly that no
    recent weight is on file rather than estimating one (Batch 176).
    """

    if weight_kg is None:
        return None
    work_powers: list[float] = [
        item["avgPowerWatts"]
        for item in intervals
        if item.get("role") == "work" and isinstance(item.get("avgPowerWatts"), int | float)
    ]
    work_avg_power = sum(work_powers) / len(work_powers) if work_powers else None
    return {
        "ftpWattsPerKg": _watts_per_kg(ftp_watts, weight_kg),
        "wholeRideAvgWattsPerKg": _watts_per_kg(whole_ride_avg_power_watts, weight_kg),
        "workIntervalAvgWattsPerKg": _watts_per_kg(work_avg_power, weight_kg),
    }


def _activity_packet(row: Activity) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "garminActivityId": row.garmin_activity_id,
        "garminActivityUuid": row.garmin_activity_uuid,
        "activityName": row.activity_name,
        "activityType": row.activity_type,
        "startUtc": _dt(row.start_utc),
        "endUtc": _dt(row.end_utc),
        "durationMin": _minutes(row.duration_sec),
        "elapsedDurationMin": _minutes(row.elapsed_duration_sec),
        "movingDurationMin": _minutes(row.moving_duration_sec),
        "distanceM": row.distance_m,
        "calories": row.calories,
        "avgHeartRateBpm": row.avg_heart_rate_bpm,
        "maxHeartRateBpm": row.max_heart_rate_bpm,
        "avgPowerWatts": row.avg_power_watts,
        "maxPowerWatts": row.max_power_watts,
        "normalizedPowerWatts": row.normalized_power_watts,
        "intensityFactor": row.intensity_factor,
        "trainingLoad": row.training_load,
        "aerobicTrainingEffect": row.aerobic_training_effect,
        "anaerobicTrainingEffect": row.anaerobic_training_effect,
        "avgCadenceRpm": row.avg_cadence_rpm,
        "maxCadenceRpm": row.max_cadence_rpm,
        "avgRespiration": row.avg_respiration,
        "maxRespiration": row.max_respiration,
        "excludeFromRecovery": row.exclude_from_recovery,
    }


def _time_series_summary(
    rows: Sequence[ActivityTimeSeries],
    ftp_watts: int | None,
) -> dict[str, Any]:
    power_values = [row.power_watts for row in rows if row.power_watts is not None]
    hr_values = [row.heart_rate_bpm for row in rows if row.heart_rate_bpm is not None]
    cadence_values = [row.cadence_rpm for row in rows if row.cadence_rpm is not None]
    respiration_values = [row.respiration for row in rows if row.respiration is not None]
    pc_values = [row.performance_condition for row in rows if row.performance_condition is not None]
    available_stamina_values = [
        row.available_stamina for row in rows if row.available_stamina is not None
    ]
    potential_stamina_values = [
        row.potential_stamina for row in rows if row.potential_stamina is not None
    ]

    return {
        "sampleCount": len(rows),
        "power": _series_stats(power_values),
        "heartRate": _series_stats(hr_values),
        "cadence": _series_stats(cadence_values),
        "respiration": _series_stats(respiration_values),
        "performanceCondition": {
            **_series_stats(pc_values),
            "start": pc_values[0] if pc_values else None,
            "end": pc_values[-1] if pc_values else None,
        },
        "stamina": {
            "availableStart": available_stamina_values[0] if available_stamina_values else None,
            "availableEnd": available_stamina_values[-1] if available_stamina_values else None,
            "availableMin": min(available_stamina_values) if available_stamina_values else None,
            "potentialStart": potential_stamina_values[0] if potential_stamina_values else None,
            "potentialEnd": potential_stamina_values[-1] if potential_stamina_values else None,
        },
        "powerZones": _power_zone_distribution(rows, ftp_watts),
    }


def _series_stats(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"avg": None, "min": None, "max": None}
    return {
        "avg": round(sum(values) / len(values), 2),
        "min": min(values),
        "max": max(values),
    }


def _power_zone_distribution(
    rows: Sequence[ActivityTimeSeries],
    ftp_watts: int | None,
) -> list[dict[str, Any]]:
    if ftp_watts is None:
        return []
    counts: Counter[str] = Counter()
    for row in rows:
        zone = power_zone(row.power_watts, ftp_watts)
        if zone is None:
            continue
        counts[zone] += 1
    total = sum(counts.values())
    if total == 0:
        return []
    return [
        {
            "zone": zone,
            "sampleCount": counts[zone],
            "samplePct": round((counts[zone] / total) * 100, 1),
        }
        for zone in ("Z1", "Z2", "Z3", "Z4", "Z5", "Z6")
        if counts[zone] > 0
    ]


def _planned_ride_ir(
    planned_workouts: Sequence[PlannedWorkout],
    ftp_watts: int | None,
) -> dict[str, Any] | None:
    """Build the planned structured-workout IR (Batch 12.1) for the day's first
    structured bike workout, or ``None`` for a free/outdoor ride with no plan — in
    which case segmentation degrades to the whole-ride read (Batch 44.4)."""
    workout = _planned_ride_workout(planned_workouts)
    if workout is None:
        return None
    try:
        return build_structured_workout_ir(workout, ftp_watts=ftp_watts or DEFAULT_FTP_WATTS)
    except HTTPException:
        return None


def _planned_ride_workout(planned_workouts: Sequence[PlannedWorkout]) -> PlannedWorkout | None:
    for workout in planned_workouts:
        structured = workout.structured_workout
        if not isinstance(structured, dict) or structured.get("format") != "bike":
            continue
        if not structured.get("steps"):
            continue
        return workout
    return None


def _planned_workout_packet(row: PlannedWorkout) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "workoutDate": row.workout_date.isoformat(),
        "version": row.version,
        "title": row.title,
        "workoutType": row.workout_type,
        "status": row.status,
        "plannedDurationMin": row.planned_duration_min,
        "intensityTarget": row.intensity_target,
        "structuredWorkout": row.structured_workout,
        "source": row.source,
    }


def _morning_analysis_packet(row: Analysis | None) -> dict[str, Any] | None:
    if row is None:
        return None
    verdict = row.context_packet.get("verdict", {}) if isinstance(row.context_packet, dict) else {}
    return {
        "id": str(row.id),
        "generatedAtUtc": _dt(row.generated_at_utc),
        "verdict": row.verdict,
        "subjectDate": row.subject_date.isoformat() if row.subject_date else None,
        # Batch 322: what the morning decided for each session, so the read can say
        # whether he rode the call.
        "actions": (
            (verdict.get("graded") or {}).get("actions", [])
            if isinstance(verdict, dict) and isinstance(verdict.get("graded"), dict)
            else []
        ),
        "reasons": verdict.get("reasons", []) if isinstance(verdict, dict) else [],
        "planAdjustments": verdict.get("planAdjustments", []) if isinstance(verdict, dict) else [],
        "readinessInterpretation": (
            verdict.get("readinessInterpretation") if isinstance(verdict, dict) else None
        ),
    }


def _manual_entry_packet(row: ManualEntry | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": str(row.id),
        "entryDate": row.entry_date.isoformat(),
        "entryAtUtc": _dt(row.entry_at_utc),
        "activityId": str(row.activity_id) if row.activity_id else None,
        "plannedWorkoutId": str(row.planned_workout_id) if row.planned_workout_id else None,
        "plannedWorkoutVersion": row.planned_workout_version,
        "subjectiveScore": row.subjective_score,
        "rpe": row.rpe,
        # Batch 322: one clean 0-10 effort, and his legs. An older entry on another scale
        # (6-20 Borg, say) is not an effort on this one, so it is left out, not guessed.
        "effort": row.rpe if row.rpe is not None and 0 <= row.rpe <= 10 else None,
        "effortOffScale": row.rpe is not None and not 0 <= row.rpe <= 10,
        "legs": row.subjective_score,
        "feel": row.feel,
        "adherenceStatus": row.adherence_status,
        "actualWorkoutJson": row.actual_workout_json,
        "notes": row.notes,
    }


def _analysis_is_current(analysis: Analysis, checkin: ManualEntry | None) -> bool:
    """An analysis is current only if it was generated by the live prompt version and
    already reflects the latest post-ride check-in. Bumping ``PROMPT_VERSION`` (Batch
    44) therefore marks older analyses as stale. The hourly poll only nudges for a
    check-in; a stale read is regenerated by the ride backfill (``src.ride_analysis_backfill``),
    a new check-in, or the 20:30 backstop (same-day sessions only)."""
    return analysis_matches_prompt_and_input(
        analysis,
        prompt_version=PROMPT_VERSION,
        packet_input_key="postRideCheckIn",
        input_version=manual_entry_input_version(checkin),
    )


def _analysis_covers_post_ride_checkin(
    analysis: Analysis,
    checkin: ManualEntry | None,
) -> bool:
    packet = analysis.context_packet if isinstance(analysis.context_packet, dict) else {}
    packet_checkin = packet.get("postRideCheckIn")
    if checkin is None:
        return packet_checkin is None
    if not isinstance(packet_checkin, dict):
        return False
    return packet_checkin.get("entryAtUtc") == _dt(checkin.entry_at_utc)


def _generation_failure_reason(exc: Exception) -> str:
    reason = getattr(exc, "reason", None)
    return reason if isinstance(reason, str) else "generation_error"


def _recovery_decision_packet(activity: Activity) -> dict[str, Any]:
    if activity.exclude_from_recovery:
        return {
            "status": "excluded",
            "excluded": True,
            "reason": "Strength/wrist-HR activity is excluded from recovery decisions.",
        }
    return {
        "status": "ready_for_review",
        "excluded": False,
        "reason": "Cycling activity can inform post-workout recovery guidance.",
    }


#: Batch 322: the morning's actions that changed the ride, which he took if he rode the
#: version he was sent and that version carried the change.
_CHANGING_ACTIONS: Final = frozenset(
    {"ease_hard", "recovery", "shortened_zone2", "pick_zone2_or_tempo", "off_the_bike"}
)


def call_against_ride(
    morning: Mapping[str, Any] | None,
    grading_target: RideGradingTarget,
    deviation: Mapping[str, Any],
) -> dict[str, Any] | None:
    """The morning's call for this ride against what he rode (Batch 322). Pure.

    ``tookTheCall`` is ``True`` when he rode the version he was sent and that version is
    what the call asked for (as planned, or carrying the morning's change), ``False`` when
    he rode something else or rode the planned session the call had changed, and ``None``
    when there was no morning or no planned ride to judge.
    """

    if not isinstance(morning, Mapping) or grading_target.planned_workout is None:
        return None
    workout_id = str(grading_target.planned_workout.id)
    action = next(
        (
            str(item.get("action"))
            for item in morning.get("actions") or []
            if isinstance(item, Mapping) and str(item.get("plannedWorkoutId")) == workout_id
        ),
        None,
    )
    rode = str(deviation.get("kind") or "")
    carried_change = (
        grading_target.source == "delivered_proposal"
        and isinstance(grading_target.ir, dict)
        and grading_target.ir.get("origin") not in (None, "as_planned", "interval_editor")
    ) or bool(deviation.get("wasApprovedAdjustment"))
    if action is None:
        took: bool | None = None
    elif deviation.get("diverged") is True:
        took = False
    elif action in _CHANGING_ACTIONS:
        took = carried_change
    else:
        took = True
    return {
        "morningId": morning.get("id"),
        "morningDate": morning.get("subjectDate"),
        "morningAction": action,
        "rode": rode,
        "versionOrigin": (
            grading_target.ir.get("origin") if isinstance(grading_target.ir, dict) else None
        ),
        "tookTheCall": took,
    }


def detect_ride_deviation(
    *,
    grading_target: RideGradingTarget,
    execution: Mapping[str, Any],
    planned_workouts: Sequence[PlannedWorkout],
    workout_adherence: ManualEntry | None,
    activity: Activity,
    morning_verdict: Mapping[str, Any] | None,
    different: bool = False,
) -> dict[str, Any]:
    """Deterministically decide whether this ride diverged from the day's
    planned/delivered bike session (Batch 80, Mark's Q1a).

    Divergence fires only when a bike session was actually on the plan/delivery and
    Mark did not do it as prescribed — he skipped it and rode his own thing, or rode
    a materially different type/intensity (every gradable work interval off target in
    the same direction). It reuses the Batch 68 delivered-vs-actual grade in
    ``execution`` as the objective anchor and never flags an approved coach-adjustment
    (that is a sanctioned change, not a self-chosen override) or a graded attempt at
    the plan (some work on target). A day with no bike plan is a free ride, not an
    override, so it is not flagged. The good-call/bad-call *judgement* is left to the
    analyst prompt, anchored on the readiness + objective grade this packet carries.

    Batch 414: ``different`` is the plan link's own answer (``workout_match``) that this ride
    was another session altogether, so the two never disagree; and a ride of a day whose
    planned one another ride did is an extra, never judged against it. The model is not sent
    this: ``ride_read_facts.ride_plan`` says the same in plain words.
    """
    approved_adjustment = _is_approved_adjustment(grading_target, workout_adherence)
    source = grading_target.source
    own = grading_target.planned_workout
    # A row he skipped beside the one this ride did is not what he rode in place of.
    skipped_workout = (
        None
        if source == SOURCE_EXTRA_RIDE or (own is not None and own.status != WORKOUT_STATUS_SKIPPED)
        else _skipped_bike_workout(planned_workouts)
    )

    has_gradable_plan = (
        bool(execution.get("hasPlan")) and int(execution.get("workIntervalCount") or 0) > 0
    )
    work_count = int(execution.get("workIntervalCount") or 0)
    on_target = int(execution.get("onTargetCount") or 0)
    over = int(execution.get("overCount") or 0)
    under = int(execution.get("underCount") or 0)
    # Batch 214: a withheld grade is missing evidence, not evidence of a lighter ride.
    # "Every work interval off in the same direction" can only be claimed when every
    # work interval was actually graded.
    ungraded = int(execution.get("ungradedCount") or 0)

    diverged = False
    kind = "on_plan"
    reason = "He rode the planned session."

    if source == SOURCE_EXTRA_RIDE:
        kind = "extra_ride"
        reason = "An extra ride: another ride of the day went with the planned session."
    elif different and skipped_workout is None:
        diverged = True
        kind = "easier_than_planned"
        reason = (
            "The planned session was a hard one, and this ride stayed an easy endurance effort."
        )
    elif approved_adjustment and not different:
        kind = "approved_adjustment"
        reason = "He rode the changed session he was given."
    elif skipped_workout is not None:
        diverged = True
        kind = "skipped_and_rode"
        reason = (
            f"Skipped the planned {skipped_workout.title} and rode a self-chosen session instead."
        )
    elif source in ("planned_workout", "delivered_proposal") and has_gradable_plan and not ungraded:
        # A real attempt lands at least one work interval on target; every work
        # interval off in the SAME direction is a different session, not a fade.
        if on_target == 0 and over == 0 and under > 0:
            diverged = True
            kind = "easier_than_planned"
            reason = (
                f"Rode easier than the planned session: all {under} of the efforts he rode "
                "came in under target."
            )
        elif on_target == 0 and under == 0 and over > 0:
            diverged = True
            kind = "harder_than_planned"
            reason = (
                f"Rode harder than the planned session: all {over} of the efforts he rode "
                "came in over target."
            )
    elif source == "none":
        kind = "free_ride"
        reason = "No ride was planned for the day."

    return {
        "diverged": diverged,
        "kind": kind,
        "reason": reason,
        "wasApprovedAdjustment": approved_adjustment,
        "plannedSessionSkipped": skipped_workout is not None,
        "rodeAnotherSession": different or kind == "skipped_and_rode",
        "gradingSource": source,
        "planned": _deviation_planned_summary(
            grading_target.planned_workout or skipped_workout, grading_target.ir
        ),
        "actual": _deviation_actual_summary(execution, activity),
        "morningReadiness": _deviation_readiness(morning_verdict),
        "signals": {
            "hasGradablePlan": has_gradable_plan,
            "workIntervalCount": work_count,
            "onTargetCount": on_target,
            "overCount": over,
            "underCount": under,
            "ungradedCount": ungraded,
            "notRiddenCount": int(execution.get("notRiddenCount") or 0),
        },
    }


def _is_approved_adjustment(
    grading_target: RideGradingTarget,
    workout_adherence: ManualEntry | None,
) -> bool:
    """True when the delivered IR is a coach-adjustment Mark approved (Batch 68/69),
    so grading it against what he rode is on-plan, not a self-chosen override."""
    if grading_target.source == "delivered_proposal" and isinstance(grading_target.ir, dict):
        adjustment = grading_target.ir.get("adjustment")
        if isinstance(adjustment, dict) and adjustment.get("changed") is True:
            return True
    if workout_adherence is not None:
        actual = workout_adherence.actual_workout_json
        if isinstance(actual, dict) and actual.get("source") == "accepted_adjustment":
            return True
    return False


def _skipped_bike_workout(planned_workouts: Sequence[PlannedWorkout]) -> PlannedWorkout | None:
    for workout in planned_workouts:
        if workout.status != WORKOUT_STATUS_SKIPPED:
            continue
        if category_for_workout_type(workout.workout_type) == DAY_CATEGORY_CYCLE:
            return workout
    return None


def _deviation_planned_summary(
    workout: PlannedWorkout | None,
    ir: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if workout is None and not isinstance(ir, dict):
        return None
    summary: dict[str, Any] = {}
    if workout is not None:
        summary.update(
            {
                "title": workout.title,
                "workoutType": workout.workout_type,
                "intensityTarget": workout.intensity_target,
                "plannedDurationMin": workout.planned_duration_min,
                "status": workout.status,
            }
        )
    if isinstance(ir, dict):
        name = ir.get("name")
        summary["irName"] = name if isinstance(name, str) else None
    return summary or None


def _deviation_actual_summary(
    execution: Mapping[str, Any],
    activity: Activity,
) -> dict[str, Any]:
    return {
        "executionSummary": execution.get("summary"),
        "avgPowerWatts": activity.avg_power_watts,
        "avgHeartRateBpm": activity.avg_heart_rate_bpm,
        "durationMin": _minutes(activity.duration_sec),
    }


def _deviation_readiness(morning_verdict: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(morning_verdict, Mapping):
        return None
    return {
        "verdict": morning_verdict.get("verdict"),
        "readinessInterpretation": morning_verdict.get("readinessInterpretation"),
    }


def _dt(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _minutes(seconds: float | None) -> int | None:
    return round(seconds / 60) if seconds is not None else None

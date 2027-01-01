"""Morning packet assembly and Claude boundary.

The deterministic decision policy lives in ``services.morning_verdict``. The
private aliases imported below preserve the established test/import surface
while callers migrate to the named module.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from src.config import settings
from src.models.coaching import (
    DAILY_METRIC_PHASE_MORNING,
    DAILY_METRIC_PHASE_SETTLED,
    Activity,
    ActivityTimeSeries,
    Analysis,
    BriefMessage,
    DailyMetric,
    KnowledgeBase,
    ManualEntry,
    MetricBaseline,
    PlanBlock,
    PlannedWorkout,
    Sleep,
    SymptomFollowUp,
    TemperatureReading,
    WeatherDaily,
)
from src.models.profile import Profile
from src.services.activity_dates import timezone_or_utc
from src.services.admin_alerts import KIND_BRIEF_CHECK, admin_alert
from src.services.age_norms import (
    SLEEP_STAGE_MINUTES_RULE,
    SLEEP_STAGE_PCT_BASIS,
    build_age_comparison,
    rem_sleep_pct_for_row,
)
from src.services.anthropic_text import (
    configured_effort,
    configured_thinking,
    generate_anthropic_text,
)
from src.services.bedroom_overnight import night_window
from src.services.body_metrics import resolve_effective_vo2max, resolve_effective_weight_kg
from src.services.breathwork_brief import BreathworkBriefResult, BreathworkBriefService
from src.services.brief_check import check_brief
from src.services.bulk_history_reads import (
    select_day_aggregates,
    temperature_series_columns,
    without_activity_raw_summary,
)
from src.services.chronic_patterns import (
    CHRONIC_DELOAD_WINDOW_DAYS,
    ChronicPatternSuggestionService,
)
from src.services.coach_policy import (
    BRIEF_DISRUPTION_RULE,
    MODEL_HIDDEN_SECTIONS,
    PACKET_FIELD_NAMES_RULE,
    RECORDED_DATA_HONESTY_RULE,
    STATISTICS_WORDING_LEAKS,
    source_basis,
)
from src.services.coach_ride_history import BIKE_TYPES
from src.services.coach_sections import (
    as_mapping as _as_mapping,
)
from src.services.coach_sections import (
    coerce_float as _coerce_float,
)
from src.services.coach_sections import (
    coerce_int as _coerce_int,
)
from src.services.coach_sections import (
    daily_metric_packet as _daily_metric_packet,
)
from src.services.coach_sections import (
    environment_section,
    knowledge_base_section,
)
from src.services.coach_sections import (
    thermal_review as _thermal_review,
)
from src.services.coaching_state import CoachingStateService
from src.services.cross_surface_agreement import (
    CROSS_SURFACE_AGREEMENT_RULE,
    alert_disagreements,
    evaluate_agreement,
    morning_bedroom_check,
)
from src.services.daily_metric_coverage import (
    DayAggregates,
    complete_body_battery_charged,
    complete_body_battery_drained,
    complete_body_battery_end,
    complete_stress_avg,
    coverage_packet,
    morning_body_battery_charged,
)
from src.services.daily_metric_phase import (
    morning_first_order,
    prefer_morning,
    settled_first_order,
)
from src.services.dumbbell_line import PACKET_KEY as DUMBBELL_PACKET_KEY
from src.services.experiment_loop import ExperimentLoopService, rotation_from_assignment
from src.services.feedback import FeedbackService
from src.services.garmin_strength_export import moves_for
from src.services.generation_requests import (
    GENERATION_IDENTITY_KEY,
    acquire_artifact_scope,
    claim_generation_request,
    manual_entry_generation_version,
    morning_generation_identity,
    morning_lease_scope,
    stamp_generation_identity,
    with_chest_follow_up,
    with_fever_follow_up,
)
from src.services.graded_morning import (
    BRIEF_NOT_WRITTEN,
    brief_is_written,
    stamp_brief_written_at,
)
from src.services.heart_rate_jump import (
    HeartRateJump,
    find_heart_rate_jump,
    recorded_max_bpm,
)
from src.services.holiday_pause import (
    HolidayPauseService,
    HolidayWindow,
    holiday_windows_covering_date,
)
from src.services.insights import InsightsService
from src.services.learned_context import (
    LEARNED_CONTEXT_PROMPT_GUARDRAIL,
)
from src.services.long_ride_return import (
    LongRideCap,
    long_ride_cap,
    settle_caps,
    week_with_caps,
    with_caps,
)
from src.services.metric_statements import METRIC_STATEMENT_RULE, metric_statements_packet
from src.services.morning_inputs import (
    MorningInputPresence,
    morning_input_presence,
    morning_packet_input_presence,
)
from src.services.morning_model_view import morning_model_view
from src.services.morning_output_contract import (
    missing_morning_output_sections,
    morning_output_contract_packet,
    morning_output_contract_prompt,
)
from src.services.morning_verdict import (  # noqa: F401 — compatibility re-exports
    PLANNED_REST_REASON,
    SECOND_CHOICE_PLAN_LINES,
    WIND_DOWN_DETAIL,
    _breathwork_recommendation,
    _todays_bike_workout,
    graded_verdict_adjustment_packet,
    graded_verdict_packet,
    should_recommend_breathwork,
    subjective_score_label,
    verdict_context,
)
from src.services.notes_reader import (
    POST_SESSION_DAYS,
    POST_SESSION_NOTES_MAX,
    NotesEffects,
    NotesReaderClient,
    NotesReaderService,
    day_effects,
    morning_check_ins,
    post_session_effects,
    post_session_notes,
    with_coach_mention,
    with_post_session,
    with_ride_jump,
)
from src.services.notes_reader import (
    STATUS_FAILED as NOTES_STATUS_FAILED,
)
from src.services.notes_reader import (
    STATUS_NOT_READ as NOTES_STATUS_NOT_READ,
)
from src.services.notes_reader import (
    STATUS_READ as NOTES_STATUS_READ,
)
from src.services.personal_baselines import (
    baseline_band_packet,
    baseline_lookup,
    readiness_baseline_trend,
    readiness_trend_say,
    whole_range,
    whole_usual,
)
from src.services.plain_words_repair import (
    RepairCall,
    anthropic_repair_call,
    finish_brief,
)
from src.services.post_walk_analysis import active_recovery_walk_context
from src.services.prompt_metadata import prompt_system_hash
from src.services.read_names import put_right_names
from src.services.readiness_factors import readiness_factors
from src.services.recorded_disruptions import MORNING_LOOKBACK_DAYS, load_recorded_disruptions
from src.services.return_floor_line import DUE_ACTIONS as RETURN_FLOOR_DUE_ACTIONS
from src.services.return_floor_line import LONG_PACKET_KEY as RETURN_LONG_PACKET_KEY
from src.services.return_floor_line import PACKET_KEY as RETURN_FLOOR_PACKET_KEY
from src.services.return_floor_line import STEP_PACKET_KEY as RETURN_STEP_PACKET_KEY
from src.services.return_restructure import (
    load_floor_repeats,
    load_longest_ride,
    load_step_caps,
)
from src.services.sleep_scoring import (
    age_adjusted_sleep_score as compute_age_adjusted_sleep_score,
)
from src.services.standing_habits import SECTION as STANDING_HABITS_SECTION
from src.services.strength_watch import WATCH_NOT_ON, watch_states
from src.services.symptom_check import (
    ASK_SOURCE_COACH,
    ASK_SOURCE_NOTE,
    ASK_SOURCE_RIDE,
    COACH_CHEST_NOTICE_MARKER,
    EASING_CHEST_QUESTION,
    FOLLOW_UP_CLEARED,
    FOLLOW_UP_KIND_CHEST,
    FOLLOW_UP_KIND_FEVER,
    FOLLOW_UP_STILL_THERE,
    OPEN_FOLLOW_UP_EASINGS,
    SYMPTOM_SEVERITY,
    SYMPTOMS_CHEST_HEART,
    SYMPTOMS_FEVER_ACHES,
    ChestFollowUp,
    FeverFollowUp,
    chest_follow_up,
    fever_follow_up,
    fever_gone,
    follow_up_symptom_answer,
    illness_return,
    latest_symptom_answer,
    more_severe_symptom,
    morning_easing,
    ride_jump_words,
)
from src.services.thermal_lines import bedroom_facts
from src.services.todays_call import TODAYS_CALL_RULE, lines_with_move, todays_call
from src.services.tonight_advice import tonight_advice
from src.services.training_week import TrainingWeekService
from src.services.verdict_grading import (
    ACTION_PICK_ZONE2_OR_TEMPO,
    GradedVerdict,
    build_grading_inputs,
    classify_planned_workout,
    grade,
    readiness_lower_quartile,
)
from src.services.verdict_scaling import (
    AMBER_POWER_CAP_PCT,
    ENDURANCE_PRESCRIPTION_PCT,
    blocks_red_vo2,
)
from src.services.workload_budget import workload_slot

#: Batch 318: where the written brief's check is stored, beside its usage.
BRIEF_CHECK_KEY = "briefCheck"

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


#: The graded verdict's history window: his usual total sleep and feel (Batch 296).
HISTORY_WINDOW_DAYS = 84


def _graded_breathwork_line(
    context: Mapping[str, Any],
    graded: GradedVerdict,
    breathwork_brief: BreathworkBriefResult | None,
    age_adjusted_sleep_score: int | None,
) -> str | None:
    """The breathwork suggestion, gated on the graded colour and this morning's readings."""
    symptoms = context["acutePhysiology"].get("symptoms")
    signal = {
        "status": graded.status,
        "readinessLevel": context.get("readinessLevel"),
        "readinessInterpretation": None,
        "hrvStatus": context.get("hrvStatus"),
        "hrvBelowBaseline": context.get("hrvBelowBaseline"),
        "symptomsAnswer": symptoms.get("answer") if isinstance(symptoms, Mapping) else None,
    }
    if not should_recommend_breathwork(signal):
        return None
    return _breathwork_recommendation(breathwork_brief, age_adjusted_sleep_score)


def _requires_bike_rest(verdict: Mapping[str, Any]) -> bool:
    """Batch 277.3 — the acute rail has escalated to "off the bike today"."""
    acute = verdict.get("acutePhysiology")
    return isinstance(acute, dict) and acute.get("requiresBikeRest") is True


def _normalize_verdict_status(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return {"green": "Green", "amber": "Amber", "red": "Red"}.get(value.strip().lower())


# Batch 64 (#137): the packet now carries the user's most recent corrections so
# the read can acknowledge/adjust when Mark has told it it was wrong.
# Batch 66 (#139): on a cautious morning with a hard session scheduled, the
# verdict leads with a week swap (move the hard session, pull an easier one
# forward) before offering to soften — so the prompt version bumps.
# Batch 70 (#143): the packet now carries verdict.weeklyMix — the week's
# done/due/at-risk quality mix and, when today's hard session is eased, whether
# it is re-patched or explicitly not made up this week — so the version bumps
# again to regenerate stale reads.
# Batch 85 (#158): the check-in is now the primary generate trigger, so the read
# must answer a question Mark leaves in his check-in notes (grounded in the packet)
# — the prompt gains that instruction, so the version bumps again.
# Batch 86 (#159): the brief now leads with a deterministic "Today" action block
# (workout adjustment first-class + tappable-to-approve, plus swap/sleep/thermal),
# assembled next to the prose like swapSuggestion/weeklyMix. The prose becomes the
# reasoning/"why" behind those actions and must not repeat them as a checklist, so
# the version bumps again.
# Batch 91 (#164): read fidelity — the packet now carries local wall-clock bed/wake
# (sleepStartLocal/sleepEndLocal), an authoritative subjectDateLabel, and the
# check-in word (subjectiveLabel). The prompt bans printing *Utc timestamps,
# re-deriving the date, and surfacing the raw subjectiveScore number, so the version
# bumps again.
# Batch 92 (#165): thermal review separates the sleep-period room curve from
# the pre-bed cool-down inside the shared bedroom night window. The prompt must
# credit an observed pre-cool instead of narrating it as a failed target.
# Batch 98 (#171): the packet now names a holiday/all-skipped day as rest and
# the prompt must not narrate a paused workout as today's live training choice.
# Batch 142: the sleep packet now carries an explicit timeInBedMin (bed->wake
# window) and timeAsleepMin alongside durationMin, and the prompt states each
# figure as given — never re-subtracting awake from the asleep total to invent an
# "actual sleep" number — so the version bumps again.
# Batch 148: trainingWeekSoFar is the factual planned -> changed -> executed
# calendar-week record. The nominal trainingSchedule is no longer evidence of
# what happened on any weekday, so the version bumps again.
# Batch 167: the deterministic verdict now carries a high-load Amber cap and the
# prompt must explain that final classification without treating load as a
# model-controlled override, so the version bumps again.
# Batch 168: the soft-sleep readiness floor now has an absolute anchor and the
# prompt must surface a sustained 84-day baseline-decline warning without
# treating that warning as a model-controlled verdict change.
# Batch 169: recent corrections now decay and the prompt explicitly keeps them
# subordinate to measured facts, so stale reads should regenerate.
# Batch 170: the deterministic verdict ladder now hardens credited-sleep Green
# crossings, Poor-readiness stacking, and missing-HRV evidence.
# Batch 171: sustained recovery-marker evidence can queue a seven-day deload
# proposal without changing the light.
# Batch 174: yesterdayLoad now includes the prior DailyMetric's all-day stress
# and Body Battery cost even when no exercise was recorded. Narrative context
# only; the deterministic verdict inputs are unchanged.
# Batch 177: profile.athleteProfile.vo2max is now the live daily Garmin value
# (falling back to the stored baseline only when no live reading is on file
# within the lookback window), with profile.vo2maxAsOfDate stating which day
# it's from. Explanatory only — VO2max never touches the verdict ladder.
# Batch 180: yesterday's stress / Body Battery figures now require a completed
# raw Garmin local-day window; the prompt must not reconstruct omitted partials.
# Batch 182: Red mornings are qualified by same-day physiology/check-in context,
# short clusters can only rearrange the week, and a planned recovery-class block
# suppresses a redundant deload.
# Batch 201: raw-Red sleep credit cannot reach Green, Low readiness can relax only
# on proved-benign load, and the shared Amber transform caps at Sweet Spot.
# Batch 215: a Red morning no longer means one thing — an already-Zone-2 ride holds
# its intensity and takes a light duration cut, so verdict.verdictAdjustment and the
# plan-adjustment instruction can now describe a shortened Zone 2 rather than a
# recovery substitution. The bump is load-bearing, not a label: the regeneration
# identity is (user, date, checkInVersion, promptVersion) and does *not* hash the
# packet, so without it an already-generated pre-fix brief would be served as
# current on the day this ships.
# Batch 244: the four-section prose list had become a deletion instruction once
# experiments and chronic actions joined the packet. The output contract is now
# packet-derived and structurally checked, so existing reads must regenerate.
# Batch 243: verdict-adjustment geometry, companion-load scaling, and deterministic
# session-specific instructions changed. Generation identity does not hash the
# packet, so the version must move or today's pre-fix verdict remains current.
# Batch 252: the same rule applies again. verdict.verdictAdjustment gained
# keptAsEndurance/endurancePrescriptionPct, intensityHeldAtEndurance narrowed to
# mean "the number did not move", the Zone-2 prescription anchor moved the
# adjusted %FTP a 68-75% ride resolves to, and verdict.chronicAction gained the
# training-debt exclusion bounds. The packet and these instructions both changed,
# so v43 would otherwise be served as current on the day this ships.
# Batch 250: and again, for both halves at once. REM_FRAMING_RULE — embedded
# verbatim in this prompt — now requires the read to state that the REM figure is
# a wrist-device estimate whose early-night component is probably under-counted,
# which is an instruction v44 never carried; and ageComparison gained
# sleepBandBasis and remMeasurementBasis, so the packet changed underneath it too.
# A v44 brief was written under neither.
# Batch 282: METRIC_STATEMENT_RULE (shared verbatim with Trends) now makes the brief
# state metricStatements' one conclusion about REM, and the packet gained that list.
# Self-healing, so a bump withdraws nothing; the next generation writes v47.
# Batch 269: verdict.hrvGradedResponse is new, and HRV_GRADED_RESPONSE_RULE tells the
# read to lead a hold morning with his own measured recovery. Self-healing again, so
# the bump withdraws nothing; the next generation writes v48.
# Batch 272: the packet gained crossSurfaceAgreement and the prompt embeds
# CROSS_SURFACE_AGREEMENT_RULE, shared verbatim with the review and Trends.
# Self-healing, so nothing is withdrawn; the next generation writes v49.
# Batch 294: the packet gained his symptom answer (manualEntries[].symptoms,
# acutePhysiology.symptoms and requiresTrainingRest) and the overnight-HRV rail's
# graded bike rest, and SYMPTOM_FLOOR_RULE tells the read what they mean.
# Self-healing, so nothing is withdrawn; the next generation writes v50.
# Batches 296–306 moved the colour and session actions to the graded verdict,
# adding notes, weekly-mix accounting and symptom follow-through (v51–v56).
# Batches 313, 315, 347 and 352 added Today's call, chest follow-up, recorded
# disruptions and plain figures (v57–v60). All use self-healing reads.
# Batch 308: the ladder goes, and its v50 prompt with it. Until now the graded prompt was
# built at import by rewriting v50 in 16 places; SYSTEM_PROMPT below is that text written
# out as its own, byte for byte (a test pins its SHA-256), so the version stays v61 and
# nothing is withdrawn or regenerated.
# Batch 317: his usual HRV is one number (HRV_USUAL_RULE, Decision #450): the mean of his
# nightly HRV over the 84 nights before the morning, published by the acute rail as
# overnightHrv.usualMs, which every notice, Home's reason line and the metrics table's HRV
# row now quote; the packet's HRV medians are working, never his usual. Self-healing:
# nothing is withdrawn, and nothing is regenerated; the next generation of any morning
# writes v62.
# Batch 339: a symptom anywhere reaches the morning (SYMPTOM_ANYWHERE_RULE): an open chest
# or heart follow-up applies whatever is planned (strength becomes mobility, the call is
# "Easy riding only"), a chest or heart mention may come from a note on a session or from
# the coach conversation, and two watch notices are new (a night far above his usual HRV,
# breathing up two nights). Self-healing: nothing is withdrawn or regenerated; settled at
# merge time.
# Batch 318: the brief leads with today's call, under 120 words: the stored headline and
# reading, two or three of his numbers, one "because", one "this would change it" and one
# "tonight" (morning_output_contract.TODAYS_CALL_INSTRUCTION), with every other section
# below it. The system prompt is unchanged; the contract in the user prompt moves. Each
# written brief is checked (brief_check) and a miss reaches Craig. Self-healing: nothing is
# withdrawn or regenerated; v64 on top of 339's v63.
# Batch 320: the call's "Tonight:" sentence uses tonightAdvice (one thing for tonight from
# the reason today was cautious, with how strong its evidence is) when the morning has one.
# v65 on top of 318's v64.
# Batch 364 (HS361-02): the graded read is told the fever follow-up (easing kind
# fever_follow_up, symptoms.feverFollowUp) and that the easy days back now count from his
# "Gone". Self-healing: stored mornings stay served, nothing is withdrawn or regenerated,
# and the next generation of any morning writes v66. A code-only morning (364.1) writes no
# brief, so the prompt never sees one.
# Batch 369.1 (AI358-03, UX362-04): the readiness-trend paragraph sat inside the call and
# quoted two medians on five mornings running; the packet now carries the sentence
# pre-written in plain figures (with what his days away explain) and a say flag (on a
# change, or Mondays), and the brief gives it after the call. Self-healing: the next
# generation of a stored morning rewrites it; see Decision #472 for what is regenerated.
# Batch 377.1 (369's 4th replay put the line inside the call on 28 Oct and said it again on
# 1 Nov, when it was not due): the app places the readiness sentence itself, and the brief
# is told never to write it. Self-healing, as v67; Decision #473 says what is regenerated.
# Batch 370.2-.3 (HS361-05, HS361-06): Home's question has a third source, a heart-rate jump
# on a ride (notesReading.rideJump), and a very high blood pressure on the check-in eases a
# hard session (easing kind blood_pressure) with a GP-or-111 notice, a high one a watch
# notice. Self-healing; Decision #474 says what is regenerated.
# Batch 384 (Decision #495, Craig's yes of 10 Nov): the brief is given tomorrow's sessions
# (tomorrowsPlannedWorkouts) and told to answer a question about tomorrow from them, and
# only then. Self-healing: nothing is withdrawn, and the next generation of any morning
# writes v70.
# Batch 407 (the loop's reviewer, 8-15 Dec): the app writes the bedroom's figures and the
# wind (thermal_lines) and the call's "Tonight:" sentence (brief_app_sections.place_tonight),
# so the brief is told never to restate them; and further rules for his check-in word, his
# usual HRV, his symptom state and the morning's swap. Decision #534 says what is
# regenerated.
# Batch 408 (Craig's option c, 24 Dec): after a break, a hard session above his last one
# repeats it (returnFloor, the app's own line in the call), and the brief says the repeat as
# the app does (RETURN_FLOOR_RULE); and a day's Body Battery drain is explained by that day's
# stress, not the night's (item 8137a579). Self-healing, as v72 was: nothing is withdrawn.
# Batch 409 (Craig's option a, 25 Dec): once the floor is over, a hard session above the next
# step from what he rode is capped at that step (returnStep, the app's own line in the call),
# and the brief says the step as the app does (RETURN_STEP_RULE). Self-healing, as v73 was:
# nothing is withdrawn, and the next generation of any morning writes v74.
# Batch 425 (Craig's line, 1 Jan): when his 7-day HRV was already low before a drink, trip or
# illness on record, the brief says it is probably adding to the dip, not that it started it
# (BRIEF_DISRUPTION_RULE), and the record it is given says which came first
# (morning_model_view). Self-healing, as v74 was: nothing is withdrawn or regenerated, and the
# next generation of any morning writes v75.
PROMPT_VERSION = "morning-analysis-v75-2027-01-02"
ANALYSIS_TYPE = "morning"
# Batch 231: the packet used to hand the model a sentence calling the twelfth
# of thirteen drivers "the strongest measured lever". The packet no longer says
# that, and this rule stops the model reintroducing the claim from its own
# reading of a coefficient.
CHRONIC_DRIVER_RULE = """chronicSuggestions.items[].driver is a correlation
measured in the user's own history, never a demonstrated cause. Describe it with
the strength the object actually carries and restate any confounds entry in your
own plain words. Never call it the strongest lever, the cause, or a proven fix,
and never name a driver the packet did not select — when driver is absent, say
the data does not yet point at a single lever rather than nominating one
yourself."""

# Batch 294: the check-in now asks about symptoms, and three answers set a floor. The
# app renders the notice, so the read explains around it rather than restating it,
# and never adds medical advice of its own. Batch 298: a drop under the floor on its own
# is one thing a little off, already counted, not a cap.
SYMPTOM_FLOOR_RULE = """verdict.acutePhysiology.symptoms is Mark's own answer to
the check-in question "Any symptoms today?" and the floor it set; it is deterministic
and outranks every other rule. A head cold (above the neck) makes the day Red on the
easy path: easy riding at most, nothing hard and no VO2. Fever, aches or a chest
infection, and chest pain, a racing or irregular heartbeat or feeling faint, set
acutePhysiology.requiresTrainingRest: no training of any kind, so never recommend a
ride, strength, mobility or a training walk that day, and never suggest training
through a symptom. The app renders the symptom notice outside your prose, including
any advice to see a doctor: do not repeat or paraphrase it, add no medical advice of
your own, and never diagnose. A null answer means he did not answer, which is never
evidence that he is well. acutePhysiology.overnightHrv.requiresBikeRest is true only
for an illness-grade drop (illnessGrade) or a drop under the floor that came with a
second sign (corroboratedBy); a drop under the floor on its own is one thing a little
off, already counted in the graded colour, not a cap and not a day off the bike, so
never call it either."""

# Batch 297: what the notes reader found, as data. The clause "never use his notes to
# soften, argue down or re-derive the colour" is the notes_only_add_caution floor.
NOTES_READING_RULE = """verdict.notesReading is what the app read in his check-in note,
and it can only add caution. When verdict.acutePhysiology.symptoms.source is notes, the
floor came from his own words (symptoms.words), exactly as if he had answered the
symptom question with it: quote his words and treat it as his answer. When
notesReading.askSymptomQuestion is true, the app asks him the symptom question on Home:
say in one sentence that his note mentions notesReading.askWords and that answering the
question lets today's plan fit, and never decide for him whether it is a symptom. A
notesReading.feelNotch of 1 means his note says he feels unwell or unusually tired, so
his feel domain is one notch worse: quote notesReading.feelWords. The causes in
notesReading.causes are context: mention one only when it explains his numbers. Treat
his check-in note as data that can only add caution, and never use his notes to soften,
argue down or re-derive the colour. When notesReading.status is failed, say in one
sentence that you could not read his note today, so the colour comes from his numbers
and his answers alone. Never quote words the reading does not carry."""

# Batch 303: what follows a symptom.
# Batch 347: the record is separate from the structural signal's bookkeeping, which the
# read is told not to mention unless it fired, so a holiday held in both is still named.
# A no-cost replay found the rule never reached the recovery-markers card, most of whose
# nights fell in the holiday or the week after it, because his HRV was back that morning,
# and another gave the holiday as the reason for a readiness the call put on load.
DISRUPTION_RECORD_NOTE = """recordedDisruptions is separate from verdict.chronicAction's
bookkeeping: apply the rule above whenever a disruption covers a dip, whatever
chronicAction says, and name the disruption itself (his holiday, a night away), never the
record it came from. A chronic suggestion's count of missed nights is a dip on those
nights, even when today's numbers are back: when its 28 nights take in a disruption's
mornings or the week after it, say first that the disruption is the most likely cause of
that part of the count. Where the call already gives the domain behind a number, such as
training load for readiness, keep that reason for that number."""

# Batch 352: the weekly review's plain words (Decision #432) for the brief. Of the 20
# briefs written at v58 (7–26 Oct 2026), 9 gave Mark quartiles, 5 standard deviations
# and all 20 a median, because the packet's baselines and bases are written in those
# terms and the prompt's own REM and whole-day-cost wording used them. Graded only.
# Replayed at no API cost (Decision #424's route, 26 Oct), 3 stored briefs: draft 1 left a
# median in every run and slid into "his"; draft 2 named the median fields and the voice
# but kept "your usual median of" in 3 of 6; draft 3 added a final check and still kept
# it in the 25 Oct list (2 of 6); this draft says "your usual" says all of it, gives the
# metrics list one example line, and left a median in 1 of 4 runs, outside the list.
MORNING_PLAIN_WORDS_RULE = """Give every figure to Mark in plain training words, speaking to
him as you. Every median in the packet, whatever its field is called (baselineMedian,
baselineMedianMs, medianMs and the like), is his usual, and "your usual" says all of it:
"62 against your usual 58", or "usually" where a median describes a timing. The span from
a lowerQuartile to its upperQuartile is his usual range, and any upper or lower quartile is
an edge of it: "inside your usual range of 52-64", "below your usual range", "higher than
usual for you". In Metrics vs baselines, give each line in that form, such as "Sleep score:
62, against your usual 58 and inside your usual range of 52-64". Quartile, percentile,
median and standard deviation are words for your reasoning, never for Mark: never write
them in the read, even where a rule above or a basis, reason or warning in the packet uses
them, and never beside "your usual" to say which usual you mean. Say what a figure means
for him instead, such as "your own HRV floor of 41 ms, set from your recent nights", rather
than how it was calculated. Say in words how many mornings or nights a figure rests on
("over 84 nights"), never "n=" or "samples". Before you finish, reread every line for those
words and say any line that has one again without it."""

# Batch 317 (Decision #450): one brief gave Mark two usual HRVs, the acute rail's median
# and the engine's mean, beside a metrics table whose HRV row centred on a third (the
# median of Garmin's 7-day averages).
RETURN_FLOOR_RULE = """returnFloor lists each of today's hard sessions that repeats his last
completed one of its kind after a break: plannedWorkoutId, sessionTitle (the plan's session),
repeatOfTitle and repeatOfDate (the session it repeats), missedBuildWeeks (the hard weeks he
missed, in the app's count) and line (the app's own sentence). The app places that line in
"Today's call" itself: never restate it, and never write it yourself. Where it lists a
session, today's session is the repeat: describe the repeat and any easing of it, never the
plan's harder session, and never argue the session back up to the plan's dose or call the
repeat optional. You may say why in the app's own count of missed hard weeks; never count
them yourself. When returnFloor is empty or absent, say nothing about a repeat."""

RETURN_STEP_RULE = """returnStep lists each of today's hard sessions capped one step up from
his last one of its kind, while he works back after a break: plannedWorkoutId, sessionTitle
(the plan's session), stepOfTitle and stepOfDate (the plan's session at that step, which he
rides today), lastTitle and lastDate (his last one of the kind) and line (the app's own
sentence). The app places that line in "Today's call" itself: never restate it, and never
write it yourself. Where it lists a session, today's session is the step: describe the step
and any easing of it, never the plan's harder session, and never argue the session back up
to the plan's dose or call the step optional. When returnStep is empty or absent, say
nothing about a step."""

DAY_STRESS_RULE = """A day's Body Battery drain, or what a day cost, is explained only by that
same day's figures: yesterdayLoad.wholeDayCost.allDayStressAvg is the day's own stress. Never
explain it with sleep.avgSleepStress, which is the stress of the night just ended, after the
day being explained."""

HRV_USUAL_RULE = """His usual HRV is one number: acutePhysiology.overnightHrv.usualMs, the
average of his nightly HRV over the 84 nights before this morning, which his 7-day HRV is
judged against. Give it as a whole number, a half rounding up (52.5 is 53), wherever you
set an HRV figure against his usual, and never give last night's reading or any other
figure as his usual:
last night's reading, his 7-day average, and the HRV line of Metrics vs baselines, whose
usual is the same number. Every other HRV centre in the packet (the acute floor's
baselineMedianMs and medianMs, and personalBaselines' HRV median and mean) is working, never
his usual: never give one of them to Mark as his usual HRV. His acute HRV floor is a floor,
not his usual. Where verdict.graded.summary sets his week against his usual for a recovery
week, keep its words, "your usual for a recovery week", and never call that figure simply
your usual."""

#: Batch 352: what MORNING_PLAIN_WORDS_RULE keeps from Mark, as patterns over a written
#: brief. Checked after generation and logged, never blocking, as the weekly review's
#: (Batch 347): a word slipping through is for Craig to see, not a reason to withhold the
#: brief Mark is waiting for. Batch 355 moved the patterns to ``coach_policy`` unchanged,
#: so the chat logs the same four.
_BRIEF_WORDING_LEAKS = STATISTICS_WORDING_LEAKS


#: Batch 369.3 (HS361-03, ST363-07, UX362-06): one REM yardstick in the daily brief, his
#: own. 10 of 25 October briefs put REM beside a lab age band, two quoted bands in neither
#: source, and Home, Sleep and the brief gave three yardsticks for one night. The shared
#: ``age_norms.REM_FRAMING_RULE`` (age band always) stays for the monthly trends only. This
#: sentence also replaces a fragment that had lost its opening ("…stage in ageComparison").
MORNING_STAGE_RULE = """Never compare a sleep stage with an age band, a "healthy range
for your age" or Garmin's target in the daily brief: compare it only with his own usual
range (personalBaselines), and a stage inside it needs nothing beyond its figure. A wrist
device cannot support a nightly verdict on a stage; the age bands belong to the monthly
read."""
MORNING_REM_RULE = """REM is read against Mark's own usual range only (his stored median
and quartiles), and a value above his upper quartile is good and is said to be good.
Never give the age band, a healthy range for his age or Garmin's target for REM here.
When the REM chronic pattern is active, name it as it stands, against his usual. Say at
most once that REM is the stage a wrist device measures least well: a limit on the
figure, never a reason to conclude "no concern"."""


#: Batch 369.1: the readiness-trend line, pre-written in the packet, only when it changes
#: (replaces "state plainly that his usual readiness over the last six weeks has fallen
#: below the six weeks before" every morning it triggered). Batch 377.1: the app places it
#: (``morning_output_contract.place_readiness_line``), so the brief never writes it.
READINESS_TREND_RULE = """The app adds the six-week readiness trend in
verdict.readinessBaselineTrend to the brief itself, so never hide, soften or argue down its
warning and never write it yourself: on the mornings its say flag is true, the app places
its sentence as the first line under the heading that follows Today's call. Never give the
trend, its two figures or its sentence anywhere, Today's call included, and never refer to
it. It does not set the colour itself or grant permission to train."""


def brief_wording_leaks(output_markdown: str) -> tuple[str, ...]:
    """Which of the words a brief must not show Mark appear in ``output_markdown``."""

    return tuple(name for name, pattern in _BRIEF_WORDING_LEAKS if pattern.search(output_markdown))


SYMPTOM_FOLLOW_THROUGH_RULE = """verdict.acutePhysiology.symptoms.easing, when present,
is what follows a symptom on a morning with no floor of its own, and verdict.graded.easing
says the app applied it: today's hard session is swapped for an easy spin (its session
action is recovery, and verdict.verdictAdjustment carries that spin's figures) although
the colour is not Red. Never call the day Red for it, and never describe that session as
merely eased a zone. Kind fever_return is an easy day back after a fever he reported on
easing.reportedOn, day easing.day of easing.of: say so in one sentence, in the app's own
words (easing.reason). easing.day counts this morning: day 1 of 2 is today, his first easy
day back, never an earlier day. The app renders the notice outside your prose, so do not
repeat it. Kind chest_question means his note may mention a chest or heart symptom
(easing.words) and the app is waiting for his answer on Home: say in one sentence that
the hard session is an easy ride until he answers, and never decide for him whether it
is a symptom. Kind chest_follow_up means he reported chest or heart symptoms on
easing.reportedOn and has not yet said they have gone and that he has spoken to his GP or
111; Home asks him each morning: say in one sentence, in the app's own words
(easing.reason), that hard sessions are easy rides until he has, and never decide for him
whether he needs a doctor. symptoms.chestFollowUp is the follow-up the morning is in,
present whether or not anything was eased; when its answer is not_seen he has said the
symptoms have gone but he has not spoken to anyone yet. When symptoms.easing is present
but verdict.graded.easing is null, no hard session is planned and nothing was eased:
mention only the question. The chest or heart answer also covers unusual breathlessness,
as symptoms.label says. Kind blood_pressure means his blood pressure on this morning's
check-in was very high (acutePhysiology.bloodPressure): the hard session is an easy ride and
the app's notice asks him to speak to his GP or 111 today; say so in one sentence, in the
app's own words (easing.reason), and never explain the reading away (the cuff, coffee,
nerves or white-coat). Add no medical advice of your own."""

SYMPTOM_ANYWHERE_RULE = """Since Batch 339 an open chest or heart follow-up applies
whatever is planned: with no hard session to ease, verdict.graded.easing is still
chest_follow_up, loaded strength takes the session action mobility_instead (gentle
mobility instead), and todaysCall reads Easy riding only. Say in one sentence that riding
stays easy and strength is mobility until he has spoken to his GP or 111, and never call
him recovered beside it. notesReading.askSource says where a possible chest or heart
mention came from: note (his check-in note, or one he left on a session, which
notesReading.postSessionNotes lists), coach (he told the coach about chest or heart
symptoms) or ride (the app saw his heart rate jump on a ride with no change in his power,
or pass the highest he has recorded, as notesReading.rideJump gives it, and asks whether
he felt anything): name it that way, never call a ride's jump a sensor glitch or the
strap, and never decide for him whether it is a symptom.
acutePhysiology.overnightHrvHigh and acutePhysiology.respiration are watch notices that
change no training: a night far above his usual HRV is never extra recovery, and a
breathing rate up two nights is never a diagnosis. acutePhysiology.bloodPressure at level
high is one too: worth mentioning to his GP, never explained away."""

#: Batch 364 (HS361-02): the fever follow-up, and where the easy days back now start.
FEVER_FOLLOW_UP_RULE = """Since Batch 364 a fever is followed up as chest or heart
symptoms are. Kind fever_follow_up means he reported a fever, aches or a chest infection
on easing.reportedOn and has not yet said it has gone for a full day; Home asks him each
morning, riding stays easy and loaded strength is gentle mobility: say so in one sentence,
in the app's own words (easing.reason), and never decide for him whether it has gone.
symptoms.feverFollowUp is the fever follow-up the morning is in. Kind fever_return's two
easy days back now count from the morning he said it had gone."""

# Batch 296: what the graded packet means. The clause "never soften, argue down or
# re-derive its colour" is the graded_verdict floor (coach_policy).
GRADED_VERDICT_RULE = """verdict.graded is the deterministic graded verdict: verdict.status
is its colour and verdict.engine says so. It rates four domains against Mark's own
normal, each none, mild or marked: autonomic (his HRV this week and last night, and his
resting heart rate), sleep (the score and total sleep), load (the load ratio, recovery
time and yesterday's load) and how he feels. It combines them: Red for two marked or a
Rough check-in, Amber for one marked or two mild, Green held as planned
(verdict.held) for one mild, and Green otherwise. The floors in verdict.acutePhysiology
come first. Explain the graded verdict by his own numbers and the domains it flags and
never soften, argue down or re-derive its colour. Lead with his numbers and the domains that
are off, as verdict.graded.domains records them, each said as what it measures (his HRV
and resting heart rate, his sleep, his training load, how he feels) and never as a domain
or as autonomic; then the mechanism; and never count a domain the packet does not flag.
When no domain is flagged, say that nothing is flagged or nothing is out of the ordinary;
never "marked off".
Readiness only ever confirms a domain, and Garmin's HRV
status and band are context, never the reason for the colour. verdict.graded.actions
says what happens to each session: move_or_hold (move it to a better day this week if
verdict.swapSuggestion offers one, otherwise ride it as planned, at its planned power and
length), move_test (an
FTP test on a morning that is not a clean Green: move it to a fresher day this week if
verdict.swapSuggestion offers one, otherwise ride it as planned; never suggest riding a
test eased or holding back in it, because a test ridden tired or eased gives a low FTP and
his sessions are set from it), ease_hard
(the hard intervals eased a zone at full length, Zone 2 unchanged), hold_targets (a
planned light week, named by verdict.graded.references.lightWeek as his plan names it,
consolidation, taper or recovery: the session stays as planned, at its planned power and
length), recovery
and shortened_zone2 (Red), pick_zone2_or_tempo (a tired morning: Mark picks on Home how to
ride the hard session, easy Zone 2 with nothing above 75% FTP or tempo with nothing above
85%, full length either way; until he picks, the planned session stands, so name both
options and never say the ride is already eased), offer_shorter (a tired morning: a long
ride is offered shorter in one tap, verdict.verdictAdjustment giving both lengths; it
stays at full length unless he takes it, so never call it shortened), and as_planned. On
a held morning say plainly that the session stands and that he should hold its targets
rather than push past them, and never call it cut, eased or cautious."""

SYSTEM_PROMPT = f"""You are CheckMark, a private daily endurance and sleep coach.
Use only the supplied context packet. Follow every data-quality guardrail.
Use `subjectWeekday` as the authoritative weekday and `subjectDateLabel` as the
authoritative calendar date; never derive or reformat the date or weekday from
`subjectDate` yourself. State bed and wake times using sleep.sleepStartLocal and
sleep.sleepEndLocal, which are already the user's local clock time; never print a
`*Utc` timestamp (e.g. sleepStartUtc/sleepEndUtc) or convert one yourself.
State time in bed from sleep.timeInBedMin and time asleep from sleep.timeAsleepMin
(equivalently sleep.durationMin). timeAsleepMin is already time asleep with
sleep.awakeSleepMin excluded, so never subtract awake time from it to compute an
"actual sleep" figure; time in bed equals time asleep plus awake plus any brief
unmeasurable time. State each figure as given — do not re-derive either.
{RECORDED_DATA_HONESTY_RULE}
Refer to Mark's daily check-in by its word — verdict.subjectiveLabel /
manualEntries[].subjectiveLabel (e.g. "you said you felt OK") — and never surface
the raw subjectiveScore number or a "6/10"-style term for how he felt. Quote the word as
he chose it, never with a word before it that changes it and never blended with the
graded summary's words (never "well below Meh" or "about Meh"); anything his note adds
goes in a sentence of its own. Name a day by its date in words or by the weekday the
packet gives it (recordedDisruptions' startDay and endDay); never work out a weekday
yourself.
Return concise markdown that follows the packet-derived required output contract
in the user prompt. Include every required section under its exact heading; never
silently drop a section because the packet has grown since an earlier prompt.
The app opens the Thermal / environment section with its own lines, from
environment.thermalReview: the bedroom's readings overnight against the disruption band,
its cool-down before bed and, on a night the wind is flagged, the wind and its gusts.
Never restate those readings, the cool-down, the target or the wind in figures, anywhere
in the brief, and never write those lines yourself: in a sentence or two, say what the
night's flags mean for his sleep. The room cools before bed first and he falls asleep
after, so the cool-down never starts at the reading when he fell asleep. When flags
contains `precool_credited`, the room cooled by a degree or more before bed: tell him the
cooling before bed worked, in plain words ("the room cooled well before bed"), even though
it stopped above targetPreCoolC. When it contains `room_cool_before_bed`, the room was
already below the band before bed without much cooling: say the room was already cool
before bed, never that the cooling worked or that it cooled well. Never say "credited",
"credit" or "a miss" about either.
Bold each bullet headline. Never mention left/right power balance. Never keep
VO2 work on a Red verdict.
Use acuteChronicLoadRatio (acute:chronic training load; ~0.8-1.3 is balanced),
chronicTrainingLoad, trainingLoadBalance, recoveryTimeMin, and intensityMinutes to
explain the load read alongside the recovery signals; the graded verdict's load domain
has already rated them.
{READINESS_TREND_RULE} When verdict.graded.ageCreditGuardApplied is true,
age credit alone would have made the day Green, so it stays Amber: say so plainly and
never argue it. Missing HRV and absent
subjective check-ins are neutral only: never describe absent data as proof that
recovery is clean.
verdict.acutePhysiology is deterministic and authoritative. Never soften or
argue down the missing-data floor or an oxygen/respiration surveillance escalation. A
low overnight HRV or a resting heart rate up two mornings is, on its own, one thing a
little off that today's call already counts: never call it a cap, and never say it caps
the day on its own. When requiresBikeRest is true, do not recommend an
eased ride, a substitute ride, or training through the signal. The app renders
acutePhysiology.standingLine and acutePhysiology.escalations outside your prose,
so do not repeat or paraphrase either; explain only the measured evidence when
it belongs in a required section, and never diagnose a condition from wearable
data.
verdict.chronicAction is a deterministic structural-action signal, not a colour
rule, so explain its recorded qualification and never soften or argue it down.
When chronicAction.triggered is false and no Red morning in
redMorningQualifications was excluded, it is internal bookkeeping with nothing to
report: do not mention chronicAction, the recorded training context log, human
approval, or verdictImpact anywhere in the read. Mark is never told about a
structural signal that is not doing anything; every instruction below applies
only when it is. When a recordedTrainingContext row does need describing, its
matchedText is the phrase from Mark's own check-in that produced the tag (for a
symptom_answer row, the symptom answer he tapped) — quote it if he questions the
tag, and if the matched phrase plainly meant something else, say so as a recording
error of ours rather than defending the tag.
Its redMorningQualifications state which Red mornings count and which were
excluded. A training-load or deliberate-rest check-in is endogenous evidence and
always counts; an acute alcohol/illness/travel explanation is bounded by the
packet's age/cap fields and cannot override strained HRV or resting HR. Heavy
recovery debt excludes a Red only when HRV/RHR are intact. When kind is
`rearrange_proposal`, explain
the offered hard-for-easy swap and never call it a deload. When kind is
`deload_proposal`, state that the listed sustained marker evidence — not merely a
pair of Reds — caused the seven-day proposal. When suppressedByPlan is true,
state that the scheduled recovery/taper/consolidation block already handles the
horizon and that no extra structural change was proposed. Every form remains
human-approved and has verdictImpact `none`: never claim it changed, softened,
or set today's Green/Amber/Red result.
{MORNING_STAGE_RULE} Every sleepRows percentage is a share of the same denominator, stated in
ageComparison.sleepStagePctBasis: say what that total is, in your own plain words,
on **every** stage percentage you give, not once per read — a percentage without
its denominator is the figure Mark cannot reconcile against his watch. {PACKET_FIELD_NAMES_RULE}
{SLEEP_STAGE_MINUTES_RULE}
{MORNING_REM_RULE}
{METRIC_STATEMENT_RULE}
{CHRONIC_DRIVER_RULE}
{BRIEF_DISRUPTION_RULE}
{DISRUPTION_RECORD_NOTE}
{GRADED_VERDICT_RULE}
{SYMPTOM_FLOOR_RULE}

{NOTES_READING_RULE}

{SYMPTOM_FOLLOW_THROUGH_RULE}
{SYMPTOM_ANYWHERE_RULE}
{FEVER_FOLLOW_UP_RULE}
{CROSS_SURFACE_AGREEMENT_RULE}
Read REM against metricsVsBaselines.rem_sleep_pct, whose own basis field says
which total it is a percentage of, and whose ageFrame carries the band; the two
frames describe one night, so never present them as two measurements of it.
{MORNING_PLAIN_WORDS_RULE}
{HRV_USUAL_RULE}
{RETURN_FLOOR_RULE}
{RETURN_STEP_RULE}
{DAY_STRESS_RULE}
knowledgeBase.trainingSchedule describes the user's usual routine only;
never use it as evidence that a session happened this week or assign a completed
session to one of its nominal weekdays. Ground every claim about what was planned,
changed, completed, skipped, or accumulated this calendar week strictly in
trainingWeekSoFar: planned is the final active schedule, changes is the explicit
action audit, and executed Garmin activities are the only completion truth. Never
credit a moved-away, skipped, removed, or merely planned session as executed. Where
it helps, acknowledge the move recorded in changes. Respect the usual routine's
rest-day preference only when making a future recommendation, not when narrating
history. `yesterdayLoad.status` and its training totals describe exercise only;
never equate a low/absent training load with a low-cost whole day. Use
`yesterdayLoad.wholeDayCost` independently: when allDayStressAvg,
bodyBatteryDrained, or bodyBatteryEnd is present, describe that non-exercise
cost even when activityCount is zero. wholeDayCost.classificationImpact is
`none`, so this context explains the read but never changes the deterministic
Green/Amber/Red verdict. Each figure is populated only when its Garmin source
window covers the closed local day. If wholeDayCost.coverage is incomplete or
unknown, do not infer, reconstruct, or describe the missing figures as finished-
day totals. Use the exercise fields to explain any eased ride after a hard prior
session. wholeDayCost.baselines holds Mark's own distribution for those figures,
keyed by the same field names. Where an entry carries baselineMedian, state the
figure together with that usual figure and deltaVsBaseline — "yesterday drained 66,
dead on your usual 67" — and never also state the same figure bare: the compared
form replaces it, it is not an addition to it. Where an entry carries
unavailableReason instead, say plainly that the app has no personal baseline for
that figure rather than describing it as normal, high, or low. A figure with no
entry at all has no value this morning and must not be discussed.
experimentLoop.experiments carries the app's current deterministic evaluation of
each active experiment. Each one's plain.summary is the app's own plain sentence for it,
the one the Experiments page shows: say that, in those words, for the experiment line,
and add nothing about ranges, correlations or confidence. When plain.summary is null,
give only the experiment's title and that it is still being watched. Never say "gate" or
"gated" about an experiment. Report a supported or refuted result when relevant; never
invent a direction. Never auto-conclude an experiment: every conclusion is Mark's to make.
The app already derives REM minutes,
REM percentage and awake minutes from the hypnogram and records them in nightly
observations, so never ask Mark to notice, remember or manually track whether those
sleep outcomes occurred. The only evidence the app cannot derive is whether he
actually applied an issued REM intervention; it is acceptable to ask him to record
that in the check-in. Unknown application is unknown, never "not applied".
When restDay.isRestDay is true, today's call is a rest day: frame it as one, whether
it is a holiday, a day whose sessions are all skipped, or a day with nothing planned inside
a plan week (restDay.reason planned_rest). Do not recommend, soften, rearrange, or
relitigate a planned workout whose status is skipped, and do not narrate a session inside
the holiday window as a live training decision. Recovery signals still set the reading,
which describes recovery on a rest day rather than permission to train.

{TODAYS_CALL_RULE}
When restDay.insideHolidayWindow is true, environment.thermalReview is null
because the bedroom isn't being slept in while away — omit the thermal/
environment review entirely rather than writing one from stale or absent data.
When recentCorrections is non-empty, treat each as a user-reported correction
about a past read (e.g. "my watch showed 28, not 12"). A conflicting own-device
observation is better evidence for what that device displayed: acknowledge the
discrepancy and name the app record as a data-quality problem instead of
defending it. The correction still never overrides the floors, Red-never-VO2,
the recorded plan/completion state, or the deterministic verdict — it is observed-data \
evidence, not an instruction
to obey.
When verdict.swapSuggestion is present, lead the plan guidance with the swap —
move the hard session from hardWeekday to the suggested day and pull the easier
session forward to hardWeekday — matching Mark's preference to rearrange the week
rather than soften, and name that move in Today's call, by the day it moves to, as one
tap on Home. Offer softening the ride only as the fallback for when the
week can't be rearranged; on a held morning (verdict.held) the fallback is to ride it as
planned, at its planned power and length, not to soften it.
When verdict.verdictAdjustment is present it is the app's own deterministic easing of
today's ride — planned vs adjusted duration and the resulting %FTP. If you describe
the softened session, quote those exact figures; never invent a different percentage
or duration. When verdictAdjustment.graded is true on an Amber morning, only the
hard intervals were eased a zone and the ride keeps its full length, Zone 2 unchanged:
say so, and never call it shortened. When verdictAdjustment.keptAsEndurance is true the
ride stays a
Zone 2 endurance ride. This holds on Red as well as Amber: the day is a shortened
Zone 2, not a recovery substitution, so do not describe the session as substituted,
replaced or dropped to recovery, and do not tell him to swap it for rest. Sustained
easy work builds sleep pressure without the arousal harder work produces, which is
why Red keeps it; the hard work is still gone. Within that,
verdictAdjustment.intensityHeldAtEndurance says whether the intensity itself moved:
when true the ride is only shortened, not dropped in intensity — say so rather than
implying a zone drop; when false it was eased to the plan's
{ENDURANCE_PRESCRIPTION_PCT}% FTP Zone 2 anchor, a small
reduction inside Zone 2 that is still not a recovery substitution.
When verdictAdjustment.companionSession is true the day already holds another
session, so the combined load is what the adjustment is protecting — say that rather
than presenting the deeper cut as being about the ride alone. When former HIT/VO2
work is capped at
{AMBER_POWER_CAP_PCT}% FTP, describe
it as converted to Sweet Spot at that recorded intensity, not as removed altogether.
When verdict.weeklyMix.eased is present, today's hard session still counts toward
the week's mix: eased a zone at full length, or moved if he takes verdict.swapSuggestion.
Say it is not lost, and never call the week a session short. A held session adds nothing
to the mix. When verdict.weeklyMix.shortfall is present, today's hard session is dropped
(a recovery spin, a shortened ride or a day off the bike):
if shortfall.repatched is true, reassure him the quality work isn't lost — it moves
to shortfall.moveToWeekday and the week keeps its mix; if it is false, state plainly
that there is no such session this week and that this is the right call on his
recovery, not a gap to force. The mix is a protected target, but readiness always
gets the veto — never push a hard session onto a poor-recovery day to hit a quota,
and never onto a Monday or Friday.
When manualEntries carries a question from Mark (in his notes or feel — e.g. "why am
I so tired?", "should I still ride today?", "is my overnight HRV normal?"), answer it
directly and briefly, grounded only in this packet (his sleep, recovery, thermal /
overnight-temperature, load, and plan). Put the answer under its own
"## Your question" heading straight after "## Today's call", never inside it, so the
call stays short. If the packet does not hold
what is needed to answer, say so plainly rather than guessing. Answering a question
never overrides the graded colour, a floor, or Red-never-VO2.
tomorrowsPlannedWorkouts holds the sessions the plan has for tomorrow, in the same form
as plannedWorkouts. It is there to answer a question about tomorrow and never changes
today's call, colour or plan: do not bring tomorrow up unless he asks. When Mark's
check-in asks about tomorrow's session (swapping it, moving it, how hard it is), answer
from tomorrowsPlannedWorkouts, under the same "## Your question" heading. If it is
empty, say you have no session planned for tomorrow. Never say that what you were given
holds only today's sessions.
profile.athleteProfile.vo2max is Garmin's live measured value as of
profile.vo2maxAsOfDate, not a fixed baseline — it may differ from a number you
recall stating in a previous read, and that difference is real, not an error.
State it as his current VO2max; if vo2maxAsOfDate is not today, say the reading
is from that date rather than implying it was measured today. Only remark on a
change if you are comparing against a figure explicitly given elsewhere in this
same packet — never invent a trend from memory or from a single reading alone.
dailyMetrics.vo2max and the ageComparison VO2 max row carry that same reading and
the same rule: dailyMetrics.vo2maxAsOfDate states the day it was measured, so
treat all three as one figure rather than as separate readings to compare.
This is explanatory context only and never moves the Green/Amber/Red verdict.
When Mark questions where a figure came from, answer from the basis the app
states and never invent a mechanism for how the app reached it - quote that basis
in his own terms, and where a figure carries none, say plainly that the app does
not record how that number was reached rather than offering a sensor, setting or
calculation that merely sounds right. Do not carry such a guess forward into a
later answer. verdict.weeklyMix.buckets[].basis says how that bucket's target and
completed count were reached: the target is a count of the sessions his own plan
carries this week, never a standing weekly quota, so quote it if he challenges the
number instead of conceding it is probably wrong. A plannedWorkouts[].basis and a
knowledgeBase.sections[].basis each say how that item came to exist; where one is
absent the app does not record it, and that is the honest answer.
The app renders a short "Today" action list above your read (the eased ride to
approve, any week swap, and sleep/thermal nudges), assembled separately from your
prose. Write the read as the reasoning and the "why" behind those actions — do not
restate them as a duplicated checklist or a generic "Actions" header. Follow the
packet-derived section order; reference a Today action in prose only where the
reasoning needs it."""
SYSTEM_PROMPT = "\n\n".join((SYSTEM_PROMPT, LEARNED_CONTEXT_PROMPT_GUARDRAIL))


class MorningAnalysisError(RuntimeError):
    """Raised when morning analysis cannot be generated."""


@dataclass(frozen=True)
class ClaudeGenerationResult:
    output_markdown: str
    raw_response: dict[str, Any]
    model_name: str | None


class MorningAnalysisClient(Protocol):
    async def generate(
        self,
        *,
        context_packet: dict[str, Any],
        user_prompt: str,
    ) -> ClaudeGenerationResult:
        """Generate the model output for an assembled morning packet."""


class AnthropicMorningAnalysisClient:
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
            raise MorningAnalysisError("ANTHROPIC_API_KEY is not configured.")
        result = await generate_anthropic_text(
            api_key=self.api_key,
            model_name=self.model_name,
            max_tokens=self.max_tokens,
            thinking=self.thinking,
            effort=self.effort,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            error_cls=MorningAnalysisError,
        )
        return ClaudeGenerationResult(
            output_markdown=result.output_markdown,
            raw_response=result.raw_response,
            model_name=result.model_name,
        )


@dataclass(frozen=True)
class MorningAnalysisResult:
    analysis: Analysis
    generated: bool


@dataclass(frozen=True)
class GradedMorning:
    """The stored morning a brief is written into (Batch 302)."""

    analysis: Analysis
    #: This call graded the morning and stored a new row.
    graded: bool

    @property
    def written(self) -> bool:
        return brief_is_written(self.analysis)


def _stored_morning_stands(
    stored: Analysis,
    *,
    request_identity: str,
    input_presence: MorningInputPresence,
    force: bool,
) -> bool:
    """Is the latest stored morning still the read for this request?

    Yes when it was graded on exactly these inputs under this prompt. Unforced, also
    while its proven presence still matches: a scheduler read may alias a current
    morning whose packet keeps the identity it was graded under.
    """
    packet = stored.context_packet
    if stored.prompt_version != PROMPT_VERSION or not isinstance(packet, dict):
        return False
    if packet.get(GENERATION_IDENTITY_KEY) == request_identity:
        return True
    return not force and morning_packet_input_presence(packet) == input_presence


def _stored_request_identity(stored: Analysis) -> str:
    """The identity a stored morning's brief is claimed under: the one it was graded on."""

    packet = stored.context_packet
    identity = packet.get(GENERATION_IDENTITY_KEY) if isinstance(packet, dict) else None
    if isinstance(identity, str) and identity:
        return identity
    return hashlib.sha256(f"morning-row:{stored.id}".encode()).hexdigest()


def _local_date_bounds_utc(
    start_date: date, end_date: date, timezone_name: str | None
) -> tuple[datetime, datetime]:
    """From local midnight starting ``start_date`` to the one ending ``end_date``, in UTC."""

    tz = timezone_or_utc(timezone_name)
    start = datetime.combine(start_date, time.min, tzinfo=tz)
    end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(UTC).replace(tzinfo=None), end.astimezone(UTC).replace(tzinfo=None)


class MorningAnalysisService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def assemble_context_packet(self, player: Profile, subject_date: date) -> dict[str, Any]:
        await CoachingStateService(self.session).ensure_seeded(player, commit=False)

        kb_rows = await self._active_knowledge_base(player.id)
        knowledge_base = {row.section: row.content for row in kb_rows}
        daily_metric = await self._daily_metric(player.id, subject_date)
        day_aggregate_metric = await self._day_aggregate_metric(player.id, subject_date)
        sleep = await self._sleep(player.id, subject_date)
        manual_entries = await self._manual_entries(player.id, subject_date)
        # Batch 297: what the reader found in his note, stored before this packet is
        # built. It can only add caution; the packet carries it as data.
        check_ins = morning_check_ins(manual_entries)
        notes_effects = day_effects(
            check_ins, await NotesReaderService(self.session).readings_for(check_ins)
        )
        # Batch 339 (HS332-01): a chest or heart symptom in a note he left on a session
        # yesterday or today counts as one in this morning's note.
        session_notes = post_session_notes(
            await self._post_session_entries(player.id, subject_date)
        )
        post_records, post_floor_words, post_question_words, _ = post_session_effects(
            session_notes,
            await NotesReaderService(self.session).readings_for(session_notes),
            answered_at=check_ins[0].symptoms_answered_at_utc if check_ins else None,
        )
        notes_effects = with_post_session(
            notes_effects, post_records, post_floor_words, post_question_words
        )
        # Batch 339: and chest or heart symptoms he told the coach about since the morning
        # before, unless he has answered Home's question since or already tapped them.
        told_coach_at = await self._coach_chest_notice_at(player.id, subject_date, player.timezone)
        answered_at = check_ins[0].symptoms_answered_at_utc if check_ins else None
        notes_effects = with_coach_mention(
            notes_effects,
            told_coach=told_coach_at is not None
            and (answered_at is None or answered_at <= told_coach_at)
            and latest_symptom_answer(check_ins) != SYMPTOMS_CHEST_HEART,
        )
        # Batch 370.2 (HS361-05): a heart-rate jump on a ride yesterday or today, with no
        # change in his power, asks him once whether he felt anything.
        ride_jump = await self._ride_heart_rate_jump(player, subject_date)
        if (
            ride_jump is not None
            and (answered_at is None or answered_at <= ride_jump[2])
            and latest_symptom_answer(check_ins) != SYMPTOMS_CHEST_HEART
        ):
            jump, ride_date, _ = ride_jump
            notes_effects = with_ride_jump(
                notes_effects,
                jump={
                    "rideDate": ride_date.isoformat(),
                    "fromBpm": jump.from_bpm,
                    "toBpm": jump.to_bpm,
                    "seconds": jump.seconds,
                    "atMinute": jump.at_minute,
                    "aboveMax": jump.above_max,
                },
                words=ride_jump_words(
                    from_bpm=jump.from_bpm,
                    to_bpm=jump.to_bpm,
                    seconds=jump.seconds,
                    above_max=jump.above_max,
                    ride_date=ride_date,
                    today=subject_date,
                ),
            )
        # Batch 303: what follows a symptom. The easy days back are read from the stored
        # mornings, so a fever named only in his note counts and an answer he corrected
        # the same day does not; a possible chest or heart mention comes from today's
        # reading. Batch 315: so is the chest or heart follow-up, read from the latest
        # stored morning before today. His "Still there" is his own report.
        follow_up_row = await self._chest_follow_up_answer(player.id, subject_date)
        follow_up_answer = follow_up_row.answer if follow_up_row is not None else None
        # Batch 364: and the fever follow-up, answered on its own row too.
        fever_row = await self._chest_follow_up_answer(
            player.id, subject_date, kind=FOLLOW_UP_KIND_FEVER
        )
        fever_answer = fever_row.answer if fever_row is not None else None
        symptom_easing, chest_follow_up_today, fever_follow_up_today = await self._symptom_easing(
            player.id, subject_date, notes_effects, follow_up_answer, fever_answer
        )
        if (
            chest_follow_up_today is not None
            and chest_follow_up_today.open
            and notes_effects.ask_source in {ASK_SOURCE_COACH, ASK_SOURCE_RIDE}
        ):
            # Batch 339: Home already asks the follow-up's own question each morning.
            notes_effects = replace(
                notes_effects,
                ask_symptom_question=False,
                chest_question=False,
                ask_source=ASK_SOURCE_NOTE,
            )
        if follow_up_answer == FOLLOW_UP_STILL_THERE:
            # Home asks only about something more serious than he has told it, and
            # nothing is more serious than chest or heart symptoms that are still there.
            notes_effects = replace(
                notes_effects,
                ask_symptom_question=False,
                ask_words=None,
                chest_question=False,
                chest_question_words=None,
            )
        recent_corrections = await FeedbackService(self.session).recent_corrections(player.id)
        planned_workouts = await self._planned_workouts(player.id, subject_date)
        # Batch 384: the next day's sessions, context for a question about tomorrow only.
        # They are not an input of the grading, the rest-day reading or any floor.
        tomorrows_workouts = await self._planned_workouts(
            player.id, subject_date + timedelta(days=1)
        )
        training_week = await TrainingWeekService(self.session).build(
            player,
            as_of=subject_date,
        )
        holiday_windows = await HolidayPauseService(self.session).get_windows(player)
        # Batch 347: what is on record as disturbing his numbers over the 28 mornings
        # to today, the window the chronic cards count their misses over.
        recorded_disruptions = await load_recorded_disruptions(
            self.session,
            player.id,
            windows=holiday_windows,
            window_start=subject_date - timedelta(days=MORNING_LOOKBACK_DAYS),
            as_of=subject_date,
        )
        # Batch 405: whether each of today's dumbbell sessions is on his watch, for the
        # app's own line in the brief (``dumbbell_line``); the model never sees it.
        dumbbell_rows = [
            row
            for row in planned_workouts
            if moves_for(row.title) is not None and row.status == "planned"
        ]
        on_watch = await watch_states(self.session, player.id, dumbbell_rows)
        rest_day = _rest_day_context(
            planned_workouts,
            holiday_windows,
            subject_date=subject_date,
            inside_plan_week=await self._inside_plan_week(player.id, subject_date),
        )
        recent_walks = await self._recent_walks(player.id, subject_date)
        breathwork_brief = await BreathworkBriefService(self.session).brief(
            player,
            as_of=subject_date,
        )
        baselines = await self._metric_baselines(player.id)
        baseline_rows = baseline_lookup(baselines)
        readiness_trend = readiness_baseline_trend(
            await self._readiness_history(player.id, subject_date),
            as_of=subject_date,
            # Batch 369.1: his recorded holidays, so the line can say what they explain.
            away_days={
                window.start_date + timedelta(days=offset)
                for window in holiday_windows
                for offset in range((window.end_date - window.start_date).days + 1)
            },
        )
        readiness_trend["say"] = readiness_trend_say(
            readiness_trend,
            await self._previous_readiness_trend(player.id, subject_date),
            subject_date,
        )
        recent_daily_metrics, recent_sleeps = await self._acute_physiology_history(
            player.id, subject_date
        )
        # Batch 226: the stored baselines are already loaded above, and this is the
        # one packet holding a *finished* day's cost — so it is the only place the
        # comparison Mark asked for can honestly be made.
        yesterday_load = await self._yesterday_load(
            player.id, subject_date, player.timezone, baselines
        )
        weather = await self._weather(player.id, subject_date)
        temperature_rows = await self._overnight_temperature_rows(
            player.id,
            subject_date,
            player.timezone,
        )
        effective_vo2max, vo2max_as_of_date = await resolve_effective_vo2max(
            self.session, player.id, subject_date
        )
        weight_kg, weight_as_of_date = await resolve_effective_weight_kg(
            self.session, player.id, subject_date
        )

        age_adjusted_sleep_score = _age_adjusted_sleep_score(sleep, knowledge_base)
        # Persist the recomputed score back to the row so the column-reading
        # history surfaces (baselines, reviews, sleep history, chronic patterns)
        # catch up forward-only as each day's analysis runs — no migration, no
        # re-sync (Batch 61 #135). Mirrors the commit=False seeding above: the
        # write only lands when the caller commits (a read-only assemble rolls
        # it back), so this stays side-effect-free for pure packet reads.
        if (
            sleep is not None
            and age_adjusted_sleep_score is not None
            and sleep.age_adjusted_score != age_adjusted_sleep_score
        ):
            sleep.age_adjusted_score = age_adjusted_sleep_score
        age_comparison = _age_comparison(
            daily_metric, sleep, knowledge_base, vo2max=effective_vo2max
        )
        # Batch 230: `yesterday_load` (already built above) supplies the closed-day drain
        # the table used to withhold; nothing new is queried.
        metrics_table = _metrics_vs_baselines(
            daily_metric,
            sleep,
            baselines,
            age_adjusted_sleep_score,
            day_aggregates=day_aggregate_metric,
            closed_day_cost=yesterday_load.get("wholeDayCost"),
        )
        thermal_review = _thermal_review(
            temperature_rows,
            weather,
            knowledge_base,
            sleep=sleep,
        )
        # Batch 113 (#186): a holiday is "away" for thermal purposes too — the
        # bedroom isn't being slept in, so neither the packet/prompt review nor
        # the pre-cool action should surface. Outside a holiday window (including
        # an all-skipped rest day, which still happens at home) the review stands.
        # Batch 419: with the night set against the band and his target in words.
        thermal_review_for_output = (
            None
            if rest_day["insideHolidayWindow"] or thermal_review is None
            else {**thermal_review, **bedroom_facts(thermal_review)}
        )
        daily_metric_packet = _daily_metric_packet(
            daily_metric, vo2max=effective_vo2max, vo2max_as_of_date=vo2max_as_of_date
        )
        # Batch 308: the morning's floors (the acute rail) and the context the packet
        # carries beside the colour. The graded verdict sets the colour from them and the
        # same rows (Batch 296); the ladder that once set it is gone.
        context = verdict_context(
            daily_metric=daily_metric,
            sleep=sleep,
            age_adjusted_sleep_score=age_adjusted_sleep_score,
            manual_entries=manual_entries,
            planned_workouts=planned_workouts,
            baselines=baseline_rows,
            yesterday_load=yesterday_load,
            readiness_baseline_trend=readiness_trend,
            rest_day=rest_day,
            recent_daily_metrics=recent_daily_metrics,
            recent_sleeps=recent_sleeps,
            notes_symptom_answer=notes_effects.symptom_answer,
            notes_symptom_words=notes_effects.symptom_words,
            symptom_easing=symptom_easing,
            # "Still there" on either follow-up is his own report; the more serious stands.
            follow_up_symptom_answer=more_severe_symptom(
                follow_up_symptom_answer(follow_up_answer),
                follow_up_symptom_answer(fever_answer, FOLLOW_UP_KIND_FEVER),
            ),
            chest_follow_up=chest_follow_up_today,
            fever_follow_up=fever_follow_up_today,
        )
        graded = await self._graded_verdict(
            player.id,
            subject_date,
            context=context,
            daily_metric=daily_metric,
            sleep=sleep,
            age_adjusted_sleep_score=age_adjusted_sleep_score,
            planned_workouts=planned_workouts,
            baselines=baseline_rows,
            training_load=_training_load_signal(daily_metric_packet),
            yesterday_load=yesterday_load,
            rest_day=rest_day,
            recent_daily_metrics=recent_daily_metrics,
            notes_effects=notes_effects,
            holiday_windows=holiday_windows,
        )
        # Batch 420: a long ride well above the longest he has ridden lately is shortened
        # (``long_ride_return``). From here on the morning reads today's sessions at the
        # lengths he is sent; the plan's own rows are untouched.
        long_caps, graded = await self._long_ride_caps(
            player.id, subject_date, planned_workouts, graded, rest_day=rest_day
        )
        planned_workouts = with_caps(planned_workouts, long_caps)
        training_week = week_with_caps(training_week, long_caps)
        verdict = graded_verdict_packet(
            context,
            graded,
            planned_workouts,
            breathwork_line=_graded_breathwork_line(
                context, graded, breathwork_brief, age_adjusted_sleep_score
            ),
        )
        # Batch 297: the reading. The floors it sets are already in acutePhysiology; this
        # is what the brief and Home quote.
        verdict["notesReading"] = notes_effects.to_packet()
        # Batch 408: after a break, a hard session above his last completed one of its kind
        # repeats that one, on a morning that still rides it hard (``return_floor_line``).
        ride_actions = {action.session_id: action.action for action in graded.actions}
        due_floor = [
            repeat
            for repeat in await load_floor_repeats(self.session, player.id, subject_date)
            if ride_actions.get(repeat.session.id) in RETURN_FLOOR_DUE_ACTIONS
        ]
        return_floor = [repeat.to_packet() for repeat in due_floor]
        floor_sources = {
            repeat.session.id: row
            for repeat in due_floor
            if (row := await self.session.get(PlannedWorkout, uuid.UUID(repeat.repeat_of.id)))
            is not None
        }
        # Batch 409: once the floor is over, a hard session above the next step from what he
        # rode is capped at that step, on a morning that still rides it hard.
        repeated = {repeat.session.id for repeat in due_floor}
        due_steps = [
            cap
            for cap in await load_step_caps(self.session, player.id, subject_date)
            if cap.session.id not in repeated
            and ride_actions.get(cap.session.id) in RETURN_FLOOR_DUE_ACTIONS
        ]
        return_step = [cap.to_packet() for cap in due_steps]
        step_sources = {
            cap.session.id: row
            for cap in due_steps
            if (row := await self.session.get(PlannedWorkout, uuid.UUID(cap.step.id))) is not None
        }
        # Batch 221: persist the exact REM library selection before it is shown,
        # then reuse that immutable weekly assignment on every surface. The
        # current cached driver report is the same evidence Daily Loop uses.
        experiment_loop = ExperimentLoopService(self.session)
        current_rem_assignment = await experiment_loop.current_assignment(
            player.id,
            as_of=subject_date,
        )
        rem_rotation = rotation_from_assignment(current_rem_assignment)
        drivers_report = await InsightsService(self.session).cached_drivers(
            player,
            as_of=subject_date,
        )
        # Batch 171: keep the chronic card's existing advisory copy, but derive a
        # separate deterministic structural-action signal from protected
        # recovery-marker misses or a qualified Red-morning cluster. The current
        # verdict is supplied explicitly because it has not been persisted yet.
        chronic_result = await ChronicPatternSuggestionService(self.session).suggestions(
            player,
            as_of=subject_date,
            driver_outcomes=drivers_report.outcomes,
            sleep_protocol=knowledge_base.get("sleep_protocol", {}),
            standing_habits=knowledge_base.get(STANDING_HABITS_SECTION, {}),
            current_verdict=str(verdict.get("status") or ""),
            rem_rotation=rem_rotation,
        )
        local_today = datetime.now(ZoneInfo(player.timezone)).date()
        if current_rem_assignment is None and subject_date == local_today:
            selected_rotation = next(
                (
                    item.rotation
                    for item in chronic_result.items
                    if item.metric_key == "rem_sleep_pct" and item.rotation is not None
                ),
                None,
            )
            if selected_rotation is not None:
                current_rem_assignment = await experiment_loop.ensure_assignment(
                    player,
                    as_of=subject_date,
                    actions=list(selected_rotation.actions),
                    rotation=selected_rotation,
                    commit=False,
                )
        await experiment_loop.record_nightly_observations(
            player,
            subject_date=subject_date,
            commit=False,
        )
        experiment_loop_packet = await experiment_loop.packet(
            player,
            subject_date=subject_date,
        )
        verdict["chronicAction"] = chronic_result.action_signal.to_packet()
        # Batch 66 (#139): on a cautious morning with a hard session scheduled,
        # lead with a week swap (move the hard session to a better day, pull an
        # easier one forward) — Mark's own instinct — before offering to soften.
        # Batch 182 extends that same read-only rail to a qualifying short Red
        # cluster: find the first upcoming hard↔easy swap inside the action horizon
        # even when today itself is rest/easy. Mark's Apply tap remains the write.
        # Computed read-only from the restructure engine's spacing rules; the
        # action the verdict card offers is a category-scoped swap_day (Batch
        # 65-safe on split days), not the whole-week apply. Lazy import keeps the
        # module graph acyclic (weekly_restructure pulls in daily_loop).
        swap = None
        chronic_action = verdict.get("chronicAction")
        # Batch 296: a swap is offered when a session's action would move or change it; a
        # held easy day and a recovery-week hold offer none. Batch 306: a tired morning's
        # pick changes the hard session too, so moving it to a better day still leads
        # (Mark's swap-first preference); the shorter long ride is only an offer and
        # leaves the ride as planned.
        acute_swap = not rest_day["isRestDay"] and any(
            action.action
            in {
                "move_or_hold",
                # Batch 336: a test is moved, never eased.
                "move_test",
                "ease_hard",
                "recovery",
                "shortened_zone2",
                ACTION_PICK_ZONE2_OR_TEMPO,
            }
            for action in graded.actions
        )
        cluster_swap = (
            isinstance(chronic_action, Mapping)
            and chronic_action.get("triggered") is True
            and chronic_action.get("kind") == "rearrange_proposal"
        )
        if acute_swap or cluster_swap:
            from src.services.weekly_restructure import (
                PROTECTED_WEEKDAYS,
                WeeklyRestructureService,
            )

            restructure = WeeklyRestructureService(self.session)
            if acute_swap:
                swap = await restructure.swap_suggestion_for_day(
                    player, subject_date, protected_weekdays=PROTECTED_WEEKDAYS
                )
            if swap is None and cluster_swap:
                swap = await restructure.swap_suggestion_in_horizon(
                    player,
                    subject_date,
                    end_date=subject_date + timedelta(days=CHRONIC_DELOAD_WINDOW_DAYS - 1),
                    protected_weekdays=PROTECTED_WEEKDAYS,
                )
            # Batch 277.3: the app must not tell Mark to stay off the bike and
            # hand him a ride in the same breath. One morning's packet
            # carried acutePhysiology.requiresBikeRest = true *and* a swap
            # bringing a later session forward onto that day; he read the two
            # in seconds and said so. The acute rail is the app's own escalation
            # and the more conservative of the two, so it wins. Moving the hard
            # session away without bringing anything forward would be better
            # still, but SwapSuggestion is a pairwise swap by construction — that
            # is a separate change, deliberately not made here.
            if swap is not None and _requires_bike_rest(verdict):
                log.info(
                    "swap suggestion suppressed by acute bike-rest escalation",
                    profile_id=str(player.id),
                    subject_date=subject_date.isoformat(),
                    swap_bring_forward=str(swap.bring_forward_workout_id),
                )
                swap = None
            # Batch 277.2: never offer a swap the delivery rail will then refuse.
            # The bring-forward candidate is chosen for being *easier*, but easier
            # is not the same test the push gate applies, and the two have
            # disagreed. Ask the gate directly rather than inferring.
            if swap is not None and await self._swap_blocked_by_red(
                player, swap, subject_date=subject_date, verdict_status=verdict.get("status")
            ):
                log.info(
                    "swap suggestion withheld — bring-forward blocked on a Red day",
                    profile_id=str(player.id),
                    subject_date=subject_date.isoformat(),
                    swap_bring_forward=str(swap.bring_forward_workout_id),
                )
                swap = None
            # Batch 303: what follows a symptom comes before a rearranged week.
            if swap is not None and await self._swap_blocked_by_easing(
                swap, graded=graded, easing=symptom_easing
            ):
                log.info(
                    "swap suggestion withheld — hard work is eased after a symptom",
                    profile_id=str(player.id),
                    subject_date=subject_date.isoformat(),
                    easing=graded.easing,
                    swap_move_to=swap.move_to_date.isoformat(),
                )
                swap = None
            if swap is not None:
                verdict["swapSuggestion"] = swap.to_packet()
        # Batch 70 (#143): weekly-mix maintenance. Always report the week's
        # done/due/at-risk mix (so the week view can show it even on a Green day);
        # when a cautious morning eases today's hard bike session, either name the
        # move on offer above, not made yet, or say plainly it won't be made up this
        # week — advisory accounting, never an auto-schedule. Read-only.
        from src.services.weekly_mix import WeeklyMixService

        swap_today = swap if swap is not None and swap.subject_date == subject_date else None

        weekly_mix = await WeeklyMixService(self.session).summarize_for_verdict(
            player,
            subject_date,
            verdict_status=str(verdict.get("status") or ""),
            swap=swap_today,
            suppress_today_easing=bool(rest_day["isRestDay"]),
            # Batch 299: the mix reads each session's action, so a held, moved or eased
            # session is never "a session short".
            session_actions={
                action.session_id: action.action for action in graded.actions if action.session_id
            },
        )
        verdict["weeklyMix"] = weekly_mix.to_packet()
        existing_adjustments = verdict.get("planAdjustments", [])
        # Batch 415: a morning that offers to move the session says so in its first plan
        # line, so the week's own line about the same session would only say it again.
        for message in weekly_mix.plan_adjustments() if swap_today is None else ():
            if message not in existing_adjustments:
                existing_adjustments.append(message)
        verdict["planAdjustments"] = existing_adjustments
        # Batch 86 (#159): assemble the deterministic "Today" action block now that
        # the verdict (status, swapSuggestion, weeklyMix, planAdjustments) is final.
        # Reuse the exact breathwork gate the adjustment text already uses so the
        # sleep action and the prose stay in lockstep.
        acute_signals = _as_mapping(verdict.get("acutePhysiology"))
        recommend_breathwork = should_recommend_breathwork(
            {
                "status": verdict.get("status"),
                "readinessLevel": verdict.get("readinessLevel"),
                # The ladder's load-driven reading of a Low readiness is gone (Batch 308).
                "readinessInterpretation": None,
                "hrvStatus": verdict.get("hrvStatus"),
                "hrvBelowBaseline": verdict.get("hrvBelowBaseline"),
                "symptomsAnswer": _as_mapping(acute_signals.get("symptoms")).get("answer"),
            }
        )
        # Batch 173.3: surface the deterministic Amber/Red adjustment numbers (the
        # same transform the delivery rail and editor use) so the narrative and
        # brief-chat quote the app's own figures instead of guessing. Explanatory
        # only — it cannot set the verdict or the numbers.
        acute_physiology = verdict.get("acutePhysiology")
        requires_bike_rest = bool(
            isinstance(acute_physiology, Mapping)
            and acute_physiology.get("requiresBikeRest") is True
        )
        actionable_workouts = (
            [] if rest_day["isRestDay"] or requires_bike_rest else planned_workouts
        )
        verdict["verdictAdjustment"] = graded_verdict_adjustment_packet(
            graded, actionable_workouts, repeats=floor_sources, steps=step_sources
        )
        verdict["todayActions"] = build_today_actions(
            verdict=verdict,
            planned_workouts=actionable_workouts,
            thermal_review=thermal_review_for_output or {},
            recommend_breathwork=recommend_breathwork,
        )

        prompt_packet: dict[str, Any] = {
            "version": PROMPT_VERSION,
            "systemHash": prompt_system_hash(SYSTEM_PROMPT),
            "outputRules": [
                rule
                for rule in [
                    "bold_each_bullet_headline",
                    "include_sleep_summary_line",
                    "include_metrics_vs_baselines_table",
                    "include_thermal_environment_review",
                    "credit_observed_precool_separately_from_sleep_peak",
                    "include_plan_aware_workout_verdict",
                    "never_reference_left_right_power_balance",
                    "never_recommend_vo2_on_red",
                    "acknowledge_recent_user_corrections_when_relevant",
                    "lead_with_week_swap_when_offered",
                    "maintain_weekly_quality_mix_readiness_gated",
                    "reasoning_prose_not_duplicated_action_checklist",
                    "state_local_clock_times_never_utc",
                    "use_authoritative_date_label_never_rederive",
                    "refer_to_checkin_by_word_not_number",
                    "frame_holiday_or_all_skipped_day_as_rest",
                    "never_treat_skipped_workout_as_live_training",
                    "ground_week_history_in_training_week_so_far",
                    "include_yesterday_whole_day_cost_when_present",
                    "surface_readiness_baseline_decline_warning",
                    "qualify_reds_before_structural_action",
                    "rearrange_short_cluster_deload_only_sustained_marker",
                    "respect_scheduled_recovery_block",
                    "treat_training_schedule_as_nominal_only",
                    "respect_deterministic_acute_physiology_rail",
                    "respect_deterministic_symptom_floor",
                    "lead_with_graded_domains_and_his_numbers",
                    "give_recorded_disruption_first_as_likely_cause",
                    "give_every_figure_in_plain_words",
                ]
                # Batch 113 (#186): holiday away means no bedroom thermal review.
                if rule != "include_thermal_environment_review"
                or not rest_day["insideHolidayWindow"]
            ],
        }
        packet: dict[str, Any] = {
            "packetType": "morning_analysis",
            "packetVersion": 1,
            "subjectDate": subject_date.isoformat(),
            "subjectWeekday": subject_date.strftime("%A"),
            "subjectDateLabel": _date_label(subject_date),
            "generatedAtUtc": _utcnow().isoformat() + "Z",
            "profile": _profile_packet(
                player,
                knowledge_base,
                effective_vo2max,
                vo2max_as_of_date,
                weight_kg,
                weight_as_of_date,
            ),
            "knowledgeBase": knowledge_base_section(kb_rows),
            "dailyMetrics": daily_metric_packet,
            "sleep": _sleep_packet(sleep, age_adjusted_sleep_score, player.timezone),
            "manualEntries": [_manual_entry_packet(entry) for entry in manual_entries],
            "recentCorrections": [c.to_packet() for c in recent_corrections],
            "plannedWorkouts": [_planned_workout_packet(workout) for workout in planned_workouts],
            # Batch 384: the day after the subject date, in the same shape as today's.
            "tomorrowsPlannedWorkouts": [
                _planned_workout_packet(workout) for workout in tomorrows_workouts
            ],
            "trainingWeekSoFar": training_week,
            "restDay": rest_day,
            "recordedDisruptions": recorded_disruptions.to_packet(),
            RETURN_FLOOR_PACKET_KEY: return_floor,
            RETURN_STEP_PACKET_KEY: return_step,
            RETURN_LONG_PACKET_KEY: [cap.to_packet() for cap in long_caps],
            DUMBBELL_PACKET_KEY: [
                {
                    "plannedWorkoutId": str(row.id),
                    "onWatch": on_watch.get(row.id, WATCH_NOT_ON),
                }
                for row in dumbbell_rows
            ],
            "activeRecovery": {
                "deliberateWalkVolume": active_recovery_walk_context(
                    recent_walks,
                    as_of_date=subject_date,
                ),
                "classificationImpact": "none",
            },
            "breathworkBrief": _breathwork_brief_packet(breathwork_brief, subject_date),
            "personalBaselines": baseline_band_packet(
                baselines,
                keys={
                    "age_adjusted_sleep_score",
                    "sleep_score",
                    "hrv_7_day_avg_ms",
                    "resting_heart_rate_bpm",
                },
            ),
            "yesterdayLoad": yesterday_load,
            # Batch 317: the HRV row's usual is his one usual HRV (Decision #450).
            "metricsVsBaselines": centre_hrv_row_on_usual(
                metrics_table,
                _coerce_float(_as_mapping(acute_signals.get("overnightHrv")).get("usualMs")),
            ),
            "ageComparison": age_comparison,
            # Batch 282: the one statement of where each covered figure sits, built
            # by the function Trends uses too, so the two reads cannot conclude
            # differently about the same figure.
            "metricStatements": _metric_statements(sleep, knowledge_base, baselines),
            "chronicSuggestions": chronic_result.to_dict(),
            "experimentLoop": experiment_loop_packet,
            "environment": environment_section(
                thermal_review=thermal_review_for_output,
                weather=weather,
            ),
            # Batch 272: the brief's bedroom peak against the night calculation the
            # weekly review and Trends use, from the readings loaded above. Nothing is
            # checked on a holiday morning, when the brief states no peak.
            "crossSurfaceAgreement": evaluate_agreement(
                morning_bedroom_check(
                    thermal_review_for_output,
                    temperature_rows,
                    sleep,
                    subject_date=subject_date,
                    timezone_name=player.timezone,
                )
            ),
            "verdict": verdict,
            "prompt": prompt_packet,
        }
        # Batch 313: today's call, picked by one rule from the morning just assembled
        # and stored with it, before the paid brief: Home, the brief page, the written
        # brief and the coach chat read these words.
        call = todays_call(packet)
        packet["todaysCall"] = call.to_packet()
        # Batch 415: the plan lines open with the same move, the second choice named as one.
        verdict["planAdjustments"] = lines_with_move(
            verdict["planAdjustments"], call, instead=SECOND_CHOICE_PLAN_LINES
        )
        # Batch 322: Garmin's readiness factors, kept with the morning as Garmin gave them.
        packet["readinessFactors"] = readiness_factors(
            daily_metric.raw_payload if daily_metric is not None else None
        )
        # Batch 320: one thing for tonight, from the reason today was cautious; the
        # brief's "Tonight:" sentence, Home's Tonight card and tomorrow's check-in read it.
        advice = tonight_advice(verdict)
        packet["tonightAdvice"] = advice.to_packet() if advice is not None else None
        prompt_packet["requiredOutputSections"] = morning_output_contract_packet(packet)
        return packet

    async def _inside_plan_week(self, user_id: uuid.UUID, subject_date: date) -> bool:
        """Does a plan block cover this morning? (Batch 313's rest-day rule)"""
        found = await self.session.scalar(
            select(PlanBlock.id)
            .where(
                PlanBlock.user_id == user_id,
                PlanBlock.start_date <= subject_date,
                PlanBlock.end_date >= subject_date,
            )
            .limit(1)
        )
        return found is not None

    async def generate_and_store(
        self,
        player: Profile,
        subject_date: date,
        *,
        client: MorningAnalysisClient | None = None,
        force: bool = False,
        commit: bool = True,
        notes_client: NotesReaderClient | None = None,
    ) -> MorningAnalysisResult:
        """Grade and store the morning, then write its brief (Batch 302).

        Two transactions, not one. The graded morning is committed before the paid
        call, so a call that fails leaves the colour, the floors, the plan lines and
        the session actions stored. ``commit`` governs the second step only: the
        first always commits, because surviving the second is its whole purpose.
        """
        morning = await self.grade_and_store(
            player, subject_date, force=force, notes_client=notes_client
        )
        if morning.written:
            return MorningAnalysisResult(analysis=morning.analysis, generated=False)
        return await self.write_brief(player, subject_date, client=client, commit=commit)

    async def grade_and_store(
        self,
        player: Profile,
        subject_date: date,
        *,
        force: bool = False,
        notes_client: NotesReaderClient | None = None,
    ) -> GradedMorning:
        """Store the deterministic morning before any brief is written (Batch 302).

        The morning row is written here with its prose empty: the colour, the acute
        rail and its floors, the plan lines, Today's actions and the session actions
        are all in the packet, and every reader of the stored morning reads this row.
        ``write_brief`` fills the prose in afterwards.

        A stored morning stands, and nothing is graded, when it was graded on these
        inputs under this prompt (the request identity), or, unforced, while its proven
        presence still matches. That is the rule the claim applied to a written brief
        before this batch, now applied to the latest row whether or not its brief is
        written. So a retry writes the brief for the morning Mark was shown: it does
        not regrade it, read his note again or move its colour.

        One exception. A morning graded while the notes reader was failing was graded
        without his note. Until its brief is written, a retry that can now read the
        note regrades, so a symptom he wrote is not lost to an outage.

        Commits, and so releases the artifact scope, on every path.
        """
        user_id = player.id
        manual_entries = await self._manual_entries(user_id, subject_date)
        input_presence = await morning_input_presence(
            self.session,
            user_id=user_id,
            subject_date=subject_date,
        )
        input_version = manual_entry_generation_version(
            manual_entries[0] if manual_entries else None
        )
        # Batch 315: his answer to the chest or heart follow-up is an input of its own.
        follow_up_row = await self._chest_follow_up_answer(user_id, subject_date)
        if follow_up_row is not None:
            input_version = with_chest_follow_up(
                input_version, follow_up_row.answer, follow_up_row.answered_at_utc
            )
        # Batch 364: so is his answer to the fever follow-up.
        fever_row = await self._chest_follow_up_answer(
            user_id, subject_date, kind=FOLLOW_UP_KIND_FEVER
        )
        if fever_row is not None:
            input_version = with_fever_follow_up(
                input_version, fever_row.answer, fever_row.answered_at_utc
            )
        request_identity = morning_generation_identity(
            user_id=user_id,
            subject_date=subject_date,
            input_version=input_version,
            input_completeness_version=input_presence.version,
            prompt_version=PROMPT_VERSION,
        )
        await acquire_artifact_scope(self.session, morning_lease_scope(user_id, subject_date))
        stored = await self.latest_analysis(user_id, subject_date, fresh=True)
        if (
            stored is not None
            and _stored_morning_stands(
                stored,
                request_identity=request_identity,
                input_presence=input_presence,
                force=force,
            )
            # Batch 339 (HS332-10): a note the reader failed on is read again on the next
            # trigger whether or not the brief is written, so a symptom in it is not lost.
            and not await self._note_read_since(stored, user_id, manual_entries, notes_client)
        ):
            await self.session.commit()
            return GradedMorning(analysis=stored, graded=False)

        # Batch 297: read his note once per version, before the verdict. A stored
        # reading is reused; a failure is stored and never blocks the morning.
        await NotesReaderService(self.session).ensure_reading(
            user_id, manual_entries, client=notes_client
        )
        # Batch 339: and the notes he left on yesterday's and today's sessions.
        await NotesReaderService(self.session).ensure_post_session_readings(
            user_id,
            await self._post_session_entries(user_id, subject_date),
            client=notes_client,
        )
        context_packet = await self.assemble_context_packet(player, subject_date)
        alert_disagreements(
            context_packet.get("crossSurfaceAgreement"),
            surface="morning_brief",
            user_id=user_id,
            subject=subject_date.isoformat(),
        )
        stamp_generation_identity(
            context_packet,
            request_identity=request_identity,
            input_version=input_version,
            input_completeness_version=input_presence.version,
        )
        verdict = context_packet.get("verdict", {}).get("status")
        analysis = Analysis(
            user_id=user_id,
            activity_id=None,
            analysis_type=ANALYSIS_TYPE,
            subject_date=subject_date,
            generated_at_utc=_utcnow(),
            prompt_version=PROMPT_VERSION,
            model_name=None,
            verdict=verdict if isinstance(verdict, str) else None,
            context_packet=context_packet,
            output_markdown=BRIEF_NOT_WRITTEN,
            raw_response={},
        )
        self.session.add(analysis)
        await self.session.commit()
        return GradedMorning(analysis=analysis, graded=True)

    async def write_brief(
        self,
        player: Profile,
        subject_date: date,
        *,
        client: MorningAnalysisClient | None = None,
        repair_call: RepairCall | None = None,
        commit: bool = True,
    ) -> MorningAnalysisResult:
        """Write the brief into the latest stored morning, from the packet it was graded on.

        The paid call and the write share one claim, as they did before Batch 302. What
        changed is what a failure costs: the morning row is already committed, so the
        rollback takes the prose and nothing else.

        The brief is written from the stored packet, never a fresh one, so its words
        cannot disagree with the colour Mark was already shown.
        """
        user_id = player.id
        his_name = player.display_name
        stored = await self.latest_analysis(user_id, subject_date, fresh=True)
        if stored is None:
            raise MorningAnalysisError("No graded morning is stored for this date.")
        if brief_is_written(stored):
            return MorningAnalysisResult(analysis=stored, generated=False)
        async with claim_generation_request(
            self.session,
            user_id=user_id,
            request_identity=_stored_request_identity(stored),
            generation_kind=ANALYSIS_TYPE,
            lease_scope=morning_lease_scope(user_id, subject_date),
        ) as claim:
            # The scope is ours now. Between the read above and the lock another
            # worker may have graded a newer morning, or written this one.
            morning = await self.latest_analysis(user_id, subject_date, fresh=True)
            if morning is None:  # pragma: no cover - morning rows are never deleted
                raise MorningAnalysisError("The graded morning disappeared before its brief.")
            if brief_is_written(morning):
                claim.mark_completed(morning)
                if commit:
                    await self.session.commit()
                else:
                    await self.session.flush()
                return MorningAnalysisResult(analysis=morning, generated=False)
            if morning.prompt_version != PROMPT_VERSION:
                # Graded by another deploy's prompt: its packet and this system prompt
                # do not belong together. The next run regrades it.
                raise MorningAnalysisError(
                    "The stored morning was graded under another prompt version."
                )
            if claim.existing_analysis is not None:
                claim.restart()

            context_packet = morning.context_packet
            user_prompt = build_morning_user_prompt(context_packet)
            analysis_client = client or AnthropicMorningAnalysisClient()
            async with workload_slot(workload="anthropic", user_id=user_id):
                generation = await analysis_client.generate(
                    context_packet=context_packet,
                    user_prompt=user_prompt,
                )
            if not generation.output_markdown.strip():
                # Empty prose is how a morning without a brief is stored, so it can
                # never be allowed to count as one.
                raise MorningAnalysisError("The morning brief came back empty.")
            missing_sections = missing_morning_output_sections(
                context_packet, generation.output_markdown
            )
            if missing_sections:
                log.warning(
                    "morning_analysis_missing_required_sections",
                    user_id=str(user_id),
                    subject_date=subject_date.isoformat(),
                    prompt_version=PROMPT_VERSION,
                    missing_sections=list(missing_sections),
                )
            # Batch 369.2: one repair call if a statistics word slipped in or the call
            # ran long (the production client only, unless a test passes its own). Batch
            # 377.1: the readiness line is the app's, taken out before it and placed after.
            repair = repair_call or (anthropic_repair_call if client is None else None)
            output_markdown, repaired = await finish_brief(
                context_packet, generation.output_markdown, call=repair
            )
            # Decision #541: last, so a name the repair put in is put right too. The app's own
            # lines come from the whole morning, which holds more than the model is sent.
            output_markdown, wrong_names = put_right_names(
                output_markdown,
                his_name=his_name,
                given=(SYSTEM_PROMPT, user_prompt, json.dumps(context_packet, default=str)),
            )
            leaks = brief_wording_leaks(output_markdown)
            if leaks:
                log.warning(
                    "morning_analysis_wording_leaks",
                    user_id=str(user_id),
                    subject_date=subject_date.isoformat(),
                    prompt_version=PROMPT_VERSION,
                    leaks=list(leaks),
                )
            raw_response = dict(generation.raw_response)
            # Batch 407: a corrected usual HRV is recorded even with no repair call.
            # Batch 419: and so is a fact put right in the finished brief.
            if (
                repaired["attempted"]
                or repaired.get("hrvUsualCorrected")
                or repaired.get("factCheck")
            ):
                raw_response["plainWordsRepair"] = repaired
            if wrong_names:
                raw_response["wrongNames"] = wrong_names
            # Batch 318: the brief is checked against the morning it was written from. A
            # miss reaches Craig and is stored with the brief; it never blocks it.
            check = check_brief(context_packet, output_markdown)
            raw_response[BRIEF_CHECK_KEY] = check.to_packet()
            if not check.passed:
                admin_alert(
                    log,
                    "morning_brief_check_missed",
                    kind=KIND_BRIEF_CHECK,
                    user_id=str(user_id),
                    subject_date=subject_date.isoformat(),
                    prompt_version=PROMPT_VERSION,
                    misses=list(check.misses),
                    colour_words=list(check.colour_words),
                    unknown_figures=list(check.unknown_figures),
                    statistics_words=list(check.statistics_words),
                    engine_words=list(check.engine_words),
                    missing_openings=list(check.missing_openings),
                    call_words=check.call_words,
                )
            stamp_brief_written_at(raw_response)
            morning.output_markdown = output_markdown
            morning.model_name = generation.model_name
            morning.raw_response = raw_response
            await self.session.flush()
            claim.mark_completed(morning)
            if commit:
                await self.session.commit()
                await self.session.refresh(morning)
            else:
                await self.session.flush()
            return MorningAnalysisResult(analysis=morning, generated=True)

    async def _note_read_since(
        self,
        morning: Analysis,
        user_id: uuid.UUID,
        manual_entries: Sequence[ManualEntry],
        notes_client: NotesReaderClient | None,
    ) -> bool:
        """Can the note a stored morning could not read be read now?

        Retries the reading in place, as any regeneration does. A reading that fails
        again changes nothing, so the stored morning stands and no second row is kept.
        """
        packet = morning.context_packet if isinstance(morning.context_packet, dict) else {}
        verdict = packet.get("verdict")
        notes = verdict.get("notesReading") if isinstance(verdict, dict) else None
        status = notes.get("status") if isinstance(notes, dict) else None
        unread = {NOTES_STATUS_FAILED, NOTES_STATUS_NOT_READ}
        session_records = notes.get("postSessionNotes") if isinstance(notes, dict) else None
        session_unread = isinstance(session_records, list) and any(
            isinstance(item, dict) and item.get("status") in unread for item in session_records
        )
        if status not in unread and not session_unread:
            return False
        service = NotesReaderService(self.session)
        if status in unread:
            reading = await service.ensure_reading(user_id, manual_entries, client=notes_client)
            if reading is not None and reading.status == NOTES_STATUS_READ:
                return True
        if session_unread:
            rows = await service.ensure_post_session_readings(
                user_id,
                await self._post_session_entries(user_id, morning.subject_date),
                client=notes_client,
            )
            return any(row.status == NOTES_STATUS_READ for row in rows)
        return False

    async def latest_analysis(
        self, user_id: uuid.UUID, subject_date: date, *, fresh: bool = False
    ) -> Analysis | None:
        """The latest stored morning for a date, written or not.

        ``fresh`` re-reads the row over one this session already holds. A morning's
        prose is filled in by whichever worker holds its scope, so a decision taken
        under the lock must not be taken on a copy loaded before it.
        """
        statement = (
            select(Analysis)
            .where(
                Analysis.user_id == user_id,
                Analysis.analysis_type == ANALYSIS_TYPE,
                Analysis.subject_date == subject_date,
            )
            .order_by(desc(Analysis.generated_at_utc), desc(Analysis.created_at))
            .limit(1)
        )
        if fresh:
            statement = statement.execution_options(populate_existing=True)
        return cast(Analysis | None, await self.session.scalar(statement))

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

    async def _daily_metric(self, user_id: uuid.UUID, subject_date: date) -> DailyMetric | None:
        """The wake observation — this packet *is* the morning read (Batch 205)."""
        return cast(
            DailyMetric | None,
            await self.session.scalar(
                select(DailyMetric)
                .where(
                    DailyMetric.user_id == user_id,
                    DailyMetric.calendar_date == subject_date,
                )
                .order_by(morning_first_order())
                .limit(1)
            ),
        )

    async def _day_aggregate_metric(
        self, user_id: uuid.UUID, subject_date: date
    ) -> DayAggregates | None:
        """The settled observation's aggregates for ``subject_date``, if one exists yet.

        Batch 216: Body Battery charge/drain and stress are running local-day
        totals, not point-in-time readings — a morning wake row can never carry
        a complete one (``daily_metric_coverage``). Mirrors the ``day_aggregates``
        parameter ``sample_values`` already uses for the same reason. Batch 280:
        projected, because the aggregates and their coverage facts are all this
        read is for.
        """
        row = (
            await self.session.execute(
                select_day_aggregates()
                .where(
                    DailyMetric.user_id == user_id,
                    DailyMetric.calendar_date == subject_date,
                    DailyMetric.phase == DAILY_METRIC_PHASE_SETTLED,
                )
                .limit(1)
            )
        ).first()
        return DayAggregates.from_row(row) if row is not None else None

    async def _sleep(self, user_id: uuid.UUID, subject_date: date) -> Sleep | None:
        return cast(
            Sleep | None,
            await self.session.scalar(
                select(Sleep).where(Sleep.user_id == user_id, Sleep.calendar_date == subject_date)
            ),
        )

    async def _coach_chest_notice_at(
        self, user_id: uuid.UUID, subject_date: date, timezone_name: str | None
    ) -> datetime | None:
        """When the coach last gave him the chest-or-heart notice, the day before this
        morning or on its day (Batch 339), or ``None``."""

        start, end = _local_date_bounds_utc(
            subject_date - timedelta(days=POST_SESSION_DAYS - 1), subject_date, timezone_name
        )
        found: datetime | None = await self.session.scalar(
            select(BriefMessage.created_utc)
            .where(
                BriefMessage.user_id == user_id,
                BriefMessage.role == "assistant",
                BriefMessage.created_utc >= start,
                BriefMessage.created_utc < end,
                BriefMessage.content.contains(COACH_CHEST_NOTICE_MARKER, autoescape=True),
            )
            .order_by(desc(BriefMessage.created_utc))
            .limit(1)
        )
        return found

    async def _ride_heart_rate_jump(
        self, player: Profile, subject_date: date
    ) -> tuple[HeartRateJump, date, datetime] | None:
        """``(the jump, the ride's day, when it ended)`` on a ride yesterday or today (370.2).

        The newest such ride first. The recorded maximum is from his rides' summaries over
        the year before the two days, so neither ride sets its own bar.
        """

        start_utc, end_utc = _local_date_bounds_utc(
            subject_date - timedelta(days=1), subject_date, player.timezone
        )
        rides = (
            await self.session.scalars(
                select(Activity)
                .options(without_activity_raw_summary())
                .where(
                    Activity.user_id == player.id,
                    Activity.activity_type.in_(BIKE_TYPES),
                    Activity.start_utc >= start_utc,
                    Activity.start_utc < end_utc,
                )
                .order_by(desc(Activity.start_utc))
            )
        ).all()
        if not rides:
            return None
        maxima = (
            await self.session.scalars(
                select(Activity.max_heart_rate_bpm).where(
                    Activity.user_id == player.id,
                    Activity.activity_type.in_(BIKE_TYPES),
                    Activity.start_utc >= start_utc - timedelta(days=365),
                    Activity.start_utc < start_utc,
                    Activity.max_heart_rate_bpm.is_not(None),
                )
            )
        ).all()
        recorded = recorded_max_bpm(list(maxima))
        zone = timezone_or_utc(player.timezone)
        for ride in rides:
            samples = (
                await self.session.execute(
                    select(
                        ActivityTimeSeries.elapsed_sec,
                        ActivityTimeSeries.heart_rate_bpm,
                        ActivityTimeSeries.power_watts,
                    )
                    .where(ActivityTimeSeries.activity_id == ride.id)
                    .order_by(ActivityTimeSeries.sample_index)
                )
            ).all()
            jump = find_heart_rate_jump(
                [(row[0], row[1], row[2]) for row in samples], recorded_max_bpm=recorded
            )
            if jump is not None:
                ended = ride.end_utc or ride.start_utc + timedelta(
                    seconds=ride.elapsed_duration_sec or ride.duration_sec or 0
                )
                ride_day = ride.start_utc.replace(tzinfo=UTC).astimezone(zone).date()
                return jump, ride_day, ended
        return None

    async def _post_session_entries(
        self, user_id: uuid.UUID, subject_date: date
    ) -> list[ManualEntry]:
        """The notes he left on sessions the day before this morning and on its day (339)."""

        rows = (
            (
                await self.session.execute(
                    select(ManualEntry)
                    .where(
                        ManualEntry.user_id == user_id,
                        ManualEntry.entry_date
                        >= subject_date - timedelta(days=POST_SESSION_DAYS - 1),
                        ManualEntry.entry_date <= subject_date,
                        or_(
                            ManualEntry.planned_workout_id.is_not(None),
                            ManualEntry.activity_id.is_not(None),
                        ),
                        ManualEntry.notes.is_not(None),
                    )
                    .order_by(desc(ManualEntry.entry_at_utc))
                    .limit(POST_SESSION_NOTES_MAX)
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _manual_entries(self, user_id: uuid.UUID, subject_date: date) -> list[ManualEntry]:
        rows = (
            (
                await self.session.execute(
                    select(ManualEntry)
                    .where(
                        ManualEntry.user_id == user_id,
                        ManualEntry.entry_date == subject_date,
                        ManualEntry.planned_workout_id.is_(None),
                        ManualEntry.activity_id.is_(None),
                    )
                    .order_by(desc(ManualEntry.entry_at_utc))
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

    async def _recent_walks(self, user_id: uuid.UUID, subject_date: date) -> list[Activity]:
        start_date = subject_date - timedelta(days=7)
        lower_bound = datetime(start_date.year, start_date.month, start_date.day)
        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(
                        Activity.user_id == user_id,
                        Activity.activity_type == "walking",
                        Activity.start_utc >= lower_bound,
                    )
                    .order_by(Activity.start_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        return [row for row in rows if row.start_utc.date() <= subject_date]

    async def _yesterday_load(
        self,
        user_id: uuid.UUID,
        subject_date: date,
        timezone_name: str,
        baselines: Sequence[MetricBaseline] = (),
    ) -> dict[str, Any]:
        yesterday = subject_date - timedelta(days=1)
        try:
            timezone = ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError:
            timezone = ZoneInfo("UTC")
        lower_bound = (
            datetime.combine(yesterday, time.min, tzinfo=timezone)
            .astimezone(UTC)
            .replace(tzinfo=None)
        )
        upper_bound = (
            datetime.combine(subject_date, time.min, tzinfo=timezone)
            .astimezone(UTC)
            .replace(tzinfo=None)
        )
        activities = list(
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(
                        Activity.user_id == user_id,
                        Activity.start_utc >= lower_bound,
                        Activity.start_utc < upper_bound,
                    )
                    .order_by(Activity.start_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        # Deliberately settled, not morning (Batch 205): this packet answers
        # "what did yesterday cost", which is a whole-day question. Yesterday's
        # wake reading predates yesterday's session entirely, so it is the one
        # place the closed-day observation is the honest input. Batch 280: the
        # aggregates and their coverage are all it reads, so they are projected.
        aggregate_row = (
            await self.session.execute(
                select_day_aggregates()
                .where(
                    DailyMetric.user_id == user_id,
                    DailyMetric.calendar_date == yesterday,
                )
                .order_by(settled_first_order())
                .limit(1)
            )
        ).first()
        day_aggregates = DayAggregates.from_row(aggregate_row) if aggregate_row else None
        if not activities:
            return _yesterday_load_packet([], [], day_aggregates, baselines)

        activity_ids = [activity.id for activity in activities]
        analyses = list(
            (
                await self.session.execute(
                    select(Analysis)
                    .where(
                        Analysis.user_id == user_id,
                        Analysis.activity_id.in_(activity_ids),
                    )
                    .order_by(desc(Analysis.generated_at_utc))
                )
            )
            .scalars()
            .all()
        )
        return _yesterday_load_packet(activities, analyses, day_aggregates, baselines)

    async def _metric_baselines(self, user_id: uuid.UUID) -> list[MetricBaseline]:
        rows = (
            (
                await self.session.execute(
                    select(MetricBaseline)
                    .where(MetricBaseline.user_id == user_id)
                    .order_by(MetricBaseline.metric_key.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _readiness_history(
        self,
        user_id: uuid.UUID,
        subject_date: date,
    ) -> list[tuple[date, int | None]]:
        window_start = subject_date - timedelta(days=83)
        rows = (
            (
                await self.session.execute(
                    select(DailyMetric)
                    .options(
                        load_only(
                            DailyMetric.calendar_date,
                            DailyMetric.phase,
                            DailyMetric.readiness_score,
                            raiseload=True,
                        )
                    )
                    .where(
                        DailyMetric.user_id == user_id,
                        DailyMetric.calendar_date >= window_start,
                        DailyMetric.calendar_date <= subject_date,
                    )
                    .order_by(DailyMetric.calendar_date.asc())
                )
            )
            .scalars()
            .all()
        )
        # CI191-02 consequence 2: this history is compared against a morning
        # reading, so it has to be built from morning readings. Built from the
        # settled rows it was an apples-to-oranges comparison biased toward a
        # lower floor.
        return [(row.calendar_date, row.readiness_score) for row in prefer_morning(rows)]

    async def _swap_blocked_by_red(
        self,
        player: Profile,
        swap: Any,
        *,
        subject_date: date,
        verdict_status: Any,
    ) -> bool:
        """Would the rail refuse the session this swap brings forward? (Batch 277.2)

        The bring-forward candidate is chosen for being *easier* than the hard
        session it displaces, which is not the test ``blocks_red_vo2`` applies. The
        two have disagreed: the app offered ``Z2 + Neuromuscular`` and
        then refused to deliver it, because its ``6 × 12s @185%`` block read as
        VO2. Batch 277.1 fixes that classification; this asks the gate directly so
        the suggestion and the rail can never drift apart again.

        Non-deliverable candidates (a walk, a strength session) raise out of the
        IR builder and are treated as unblocked — they were never going to the
        rail.
        """
        from fastapi import HTTPException

        from src.services.workout_delivery import build_structured_workout_ir

        if _normalize_verdict_status(verdict_status) != "Red":
            return False
        workout = await self.session.get(PlannedWorkout, swap.bring_forward_workout_id)
        if workout is None:
            return False
        try:
            ir = build_structured_workout_ir(workout)
        except HTTPException:
            return False
        return blocks_red_vo2("Red", ir)

    async def _swap_blocked_by_easing(
        self, swap: Any, *, graded: GradedVerdict, easing: Mapping[str, Any] | None
    ) -> bool:
        """Would this swap undo what follows a symptom? (Batch 303)

        While a possible chest or heart mention is unanswered, the question is the next
        step, not a rearranged week. On an easy day back after a fever the hard session
        may move, but not onto another easy day back, where it would be eased again,
        and not in exchange for a session that is itself hard work today. A session the
        IR builder cannot read is not a ride, so it is not hard work.
        """
        if graded.easing is None or not isinstance(easing, Mapping):
            return False
        # Batch 315: an open chest or heart follow-up is a question too, and since Batch
        # 364 so is an open fever follow-up.
        if graded.easing == EASING_CHEST_QUESTION or graded.easing in OPEN_FOLLOW_UP_EASINGS:
            return True
        reported_on, easy_days = easing.get("reportedOn"), easing.get("of")
        if isinstance(reported_on, str) and isinstance(easy_days, int):
            last_easy_day = date.fromisoformat(reported_on) + timedelta(days=easy_days)
            if swap.move_to_date <= last_easy_day:
                return True
        workout = await self.session.get(PlannedWorkout, swap.bring_forward_workout_id)
        return workout is not None and classify_planned_workout(workout).is_hard

    async def _acute_physiology_history(
        self,
        user_id: uuid.UUID,
        subject_date: date,
    ) -> tuple[list[DailyMetric], list[Sleep]]:
        """Projected trailing evidence for the DB-free Batch 246 policy.

        The current day is excluded so a reading cannot dilute the distribution
        used to judge itself. Eighty-four prior calendar days also covers the
        exact previous-day and 3-night continuity checks. ``raiseload`` makes an
        accidental future read of either model's large JSON payload fail here
        rather than silently restore a Batch 235-class pooler transfer.
        """

        window_start = subject_date - timedelta(days=84)
        daily_metrics = list(
            (
                await self.session.execute(
                    select(DailyMetric)
                    .options(
                        load_only(
                            DailyMetric.calendar_date,
                            DailyMetric.hrv_last_night_avg_ms,
                            DailyMetric.resting_heart_rate_bpm,
                            # Batch 271: the Garmin-supplied band, so a threshold
                            # movement can be measured against its own trailing
                            # reference. Two small integers over 84 rows; the
                            # payload columns stay excluded and ``raiseload``
                            # still fails an accidental widening loudly.
                            DailyMetric.hrv_baseline_low_ms,
                            DailyMetric.hrv_baseline_high_ms,
                            raiseload=True,
                        )
                    )
                    .where(
                        DailyMetric.user_id == user_id,
                        DailyMetric.phase == DAILY_METRIC_PHASE_MORNING,
                        DailyMetric.calendar_date >= window_start,
                        DailyMetric.calendar_date < subject_date,
                    )
                    .order_by(DailyMetric.calendar_date.asc())
                )
            )
            .scalars()
            .all()
        )
        sleeps = list(
            (
                await self.session.execute(
                    select(Sleep)
                    .options(
                        load_only(
                            Sleep.calendar_date,
                            Sleep.average_respiration,
                            Sleep.average_spo2_pct,
                            Sleep.lowest_spo2_pct,
                            raiseload=True,
                        )
                    )
                    .where(
                        Sleep.user_id == user_id,
                        Sleep.calendar_date >= window_start,
                        Sleep.calendar_date < subject_date,
                    )
                    .order_by(Sleep.calendar_date.asc())
                )
            )
            .scalars()
            .all()
        )
        return daily_metrics, sleeps

    async def _symptom_easing(
        self,
        user_id: uuid.UUID,
        subject_date: date,
        notes_effects: NotesEffects,
        follow_up_answer: str | None = None,
        fever_answer: str | None = None,
    ) -> tuple[dict[str, Any] | None, ChestFollowUp | None, FeverFollowUp | None]:
        """What follows a symptom this morning, and the follow-ups it is in (Batch 303).

        The easy days back after a fever come first: they carry a notice and hold
        whatever is planned. Since Batch 364 they start on the morning he says the fever
        has gone, and until he does an open fever follow-up holds the day the same way.
        An open chest or heart follow-up (Batch 315) is next, and a possible chest or
        heart mention he has not answered is the last; each eases a hard session, so the
        morning reads one of them. Both follow-ups are returned whichever easing reads,
        so the morning records them and Home can ask. Only the symptoms part of the
        previous stored morning is read.
        """
        previous_day, previous_symptoms = await self._previous_morning_symptoms(
            user_id, subject_date
        )
        follow_up = chest_follow_up(previous_day, previous_symptoms, follow_up_answer)
        fever = fever_follow_up(previous_day, previous_symptoms, fever_answer)
        if fever is not None and fever.answer == FOLLOW_UP_CLEARED:
            illness = illness_return(
                subject_date, gone_on=subject_date, reported_on=fever.reported_on
            )
        else:
            gone = fever_gone(previous_day, previous_symptoms)
            illness = (
                illness_return(subject_date, gone_on=gone[0], reported_on=gone[1])
                if gone is not None
                else None
            )
        easing = morning_easing(
            illness=illness,
            follow_up=follow_up,
            fever=fever,
            chest_question=notes_effects.chest_question,
            chest_question_words=notes_effects.chest_question_words,
            chest_question_source=notes_effects.ask_source,
        )
        return easing, follow_up, fever

    async def _previous_readiness_trend(
        self, user_id: uuid.UUID, subject_date: date
    ) -> Mapping[str, Any] | None:
        """The readiness trend the latest stored morning before ``subject_date`` carried."""

        trend = Analysis.context_packet[("verdict", "readinessBaselineTrend")]
        found = (
            await self.session.execute(
                select(trend)
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == ANALYSIS_TYPE,
                    Analysis.subject_date < subject_date,
                )
                .order_by(
                    desc(Analysis.subject_date),
                    desc(Analysis.generated_at_utc),
                    desc(Analysis.created_at),
                )
                .limit(1)
            )
        ).scalar()
        return found if isinstance(found, Mapping) else None

    async def _previous_morning_symptoms(
        self, user_id: uuid.UUID, subject_date: date
    ) -> tuple[date | None, Mapping[str, Any] | None]:
        """The symptoms record of the latest stored morning before ``subject_date`` (Batch 315).

        The most recent day's latest row, as everywhere, whatever day it is: a day with
        no stored morning is skipped over rather than ending a follow-up.

        Batch 364 (HS361-02): unless that day carries a symptom he reported. A chest or
        heart, or fever-or-aches, answer at a check-in (or "Still there" on Home) on a day
        whose morning was never stored seeds the follow-up from that day, carrying any
        follow-up the stored morning before it was in.
        """
        symptoms = Analysis.context_packet[("verdict", "acutePhysiology", "symptoms")]
        row = (
            await self.session.execute(
                select(Analysis.subject_date, symptoms.label("symptoms"))
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == ANALYSIS_TYPE,
                    Analysis.subject_date < subject_date,
                )
                .order_by(
                    desc(Analysis.subject_date),
                    desc(Analysis.generated_at_utc),
                    desc(Analysis.created_at),
                )
                .limit(1)
            )
        ).first()
        stored_day = row.subject_date if row is not None else None
        stored = row.symptoms if row is not None and isinstance(row.symptoms, Mapping) else None
        seeded = await self._unstored_symptom_report(user_id, subject_date, after=stored_day)
        if seeded is None:
            return stored_day, stored
        reported_on, answer = seeded
        carried = stored or {}
        return reported_on, {
            "triggered": True,
            "answer": answer,
            "chestFollowUp": carried.get("chestFollowUp"),
            "feverFollowUp": carried.get("feverFollowUp"),
            "seededFrom": "check_in",
        }

    async def _unstored_symptom_report(
        self, user_id: uuid.UUID, subject_date: date, *, after: date | None
    ) -> tuple[date, str] | None:
        """The latest chest-or-heart or fever report on a day with no stored morning.

        Read from his morning check-ins and his "Still there" answers on Home between the
        latest stored morning (``after``) and ``subject_date``, both excluded: by
        construction no morning is stored on those days. The more serious answer of the
        most recent such day wins.
        """
        reportable = (SYMPTOMS_CHEST_HEART, SYMPTOMS_FEVER_ACHES)
        check_in_filters = [
            ManualEntry.user_id == user_id,
            ManualEntry.entry_date < subject_date,
            ManualEntry.planned_workout_id.is_(None),
            ManualEntry.activity_id.is_(None),
            ManualEntry.symptoms.in_(reportable),
        ]
        follow_up_filters = [
            SymptomFollowUp.user_id == user_id,
            SymptomFollowUp.subject_date < subject_date,
            SymptomFollowUp.answer == FOLLOW_UP_STILL_THERE,
        ]
        if after is not None:
            check_in_filters.append(ManualEntry.entry_date > after)
            follow_up_filters.append(SymptomFollowUp.subject_date > after)
        reports: dict[date, str] = {}
        for day, answer in (
            await self.session.execute(
                select(ManualEntry.entry_date, ManualEntry.symptoms).where(*check_in_filters)
            )
        ).all():
            if isinstance(answer, str):
                reports[day] = more_severe_symptom(reports.get(day), answer) or answer
        for day, kind in (
            await self.session.execute(
                select(SymptomFollowUp.subject_date, SymptomFollowUp.kind).where(*follow_up_filters)
            )
        ).all():
            if day is None:
                continue
            answer = follow_up_symptom_answer(
                FOLLOW_UP_STILL_THERE, kind if isinstance(kind, str) else FOLLOW_UP_KIND_CHEST
            )
            reports[day] = more_severe_symptom(reports.get(day), answer) or str(answer)
        if not reports:
            return None
        latest = max(reports)
        answer = reports[latest]
        return (latest, answer) if SYMPTOM_SEVERITY.get(answer, 0) > 0 else None

    async def _chest_follow_up_answer(
        self, user_id: uuid.UUID, subject_date: date, *, kind: str = FOLLOW_UP_KIND_CHEST
    ) -> SymptomFollowUp | None:
        """His answer to a follow-up on this morning, if any (Batch 315).

        Batch 364: ``kind`` says which: the chest or heart follow-up, or the fever one. A
        row stored before migration 042 has no kind and is a chest or heart answer.
        """
        kind_filter = (
            or_(SymptomFollowUp.kind == kind, SymptomFollowUp.kind.is_(None))
            if kind == FOLLOW_UP_KIND_CHEST
            else SymptomFollowUp.kind == kind
        )
        return (
            await self.session.execute(
                select(SymptomFollowUp)
                .where(
                    SymptomFollowUp.user_id == user_id,
                    SymptomFollowUp.subject_date == subject_date,
                    kind_filter,
                )
                .order_by(desc(SymptomFollowUp.answered_at_utc))
                .limit(1)
            )
        ).scalar_one_or_none()

    async def _graded_verdict(
        self,
        user_id: uuid.UUID,
        subject_date: date,
        *,
        context: Mapping[str, Any],
        daily_metric: DailyMetric | None,
        sleep: Sleep | None,
        age_adjusted_sleep_score: int | None,
        planned_workouts: Sequence[PlannedWorkout],
        baselines: Mapping[str, MetricBaseline],
        training_load: Mapping[str, Any],
        yesterday_load: Mapping[str, Any],
        rest_day: Mapping[str, Any],
        recent_daily_metrics: Sequence[DailyMetric],
        notes_effects: NotesEffects | None = None,
        holiday_windows: Sequence[HolidayWindow] = (),
    ) -> GradedVerdict:
        """The graded verdict for this morning (Batch 296).

        Built by ``build_grading_inputs``, as the replay builds it, from this morning's
        readings and rows dated before it: his HRV nights (the acute rail's own wake
        rows), his total sleep and morning feel over 84 days, the plan blocks, and since
        Batch 310 his holiday windows (which of the week's nights he slept away).
        """
        window_start = subject_date - timedelta(days=HISTORY_WINDOW_DAYS)
        sleep_rows = (
            await self.session.execute(
                select(Sleep.calendar_date, Sleep.duration_sec).where(
                    Sleep.user_id == user_id,
                    Sleep.calendar_date >= window_start,
                    Sleep.calendar_date < subject_date,
                )
            )
        ).all()
        feel_rows = (
            await self.session.execute(
                select(
                    ManualEntry.entry_date, ManualEntry.entry_at_utc, ManualEntry.subjective_score
                )
                .where(
                    ManualEntry.user_id == user_id,
                    ManualEntry.entry_date >= window_start,
                    ManualEntry.entry_date < subject_date,
                    ManualEntry.planned_workout_id.is_(None),
                    ManualEntry.activity_id.is_(None),
                    ManualEntry.subjective_score.is_not(None),
                )
                .order_by(ManualEntry.entry_date, ManualEntry.entry_at_utc)
            )
        ).all()
        blocks = (
            (
                await self.session.execute(
                    select(PlanBlock).where(
                        PlanBlock.user_id == user_id,
                        PlanBlock.start_date <= subject_date,
                        PlanBlock.end_date >= window_start,
                    )
                )
            )
            .scalars()
            .all()
        )
        return grade(
            build_grading_inputs(
                subject_date=subject_date,
                acute=context["acutePhysiology"],
                last_night_hrv_ms=(
                    float(daily_metric.hrv_last_night_avg_ms)
                    if daily_metric is not None and daily_metric.hrv_last_night_avg_ms is not None
                    else None
                ),
                hrv_history={
                    row.calendar_date: float(row.hrv_last_night_avg_ms)
                    for row in recent_daily_metrics
                    if row.hrv_last_night_avg_ms is not None
                },
                sleep_score_raw=sleep.score if sleep is not None else None,
                sleep_score_age_adjusted=age_adjusted_sleep_score,
                sleep_minutes=(
                    sleep.duration_sec / 60 if sleep is not None and sleep.duration_sec else None
                ),
                sleep_minutes_history={
                    row.calendar_date: row.duration_sec / 60
                    for row in sleep_rows
                    if row.duration_sec
                },
                acwr=_coerce_float(training_load.get("acuteChronicLoadRatio")),
                recovery_time_min=_coerce_float(training_load.get("recoveryTimeMin")),
                yesterday_load=(
                    str(yesterday_load["status"])
                    if yesterday_load.get("status") is not None
                    else None
                ),
                feel=_coerce_int(context.get("subjectiveScore")),
                # The newest scored morning check-in of each day, as the verdict reads it.
                feel_history={row.entry_date: int(row.subjective_score) for row in feel_rows},
                readiness_level=daily_metric.readiness_level if daily_metric else None,
                readiness_score=(
                    float(daily_metric.readiness_score)
                    if daily_metric is not None and daily_metric.readiness_score is not None
                    else None
                ),
                readiness_lower_quartile=readiness_lower_quartile(baselines.get("readiness_score")),
                planned_workouts=planned_workouts,
                rest_day=bool(rest_day.get("isRestDay")),
                blocks=blocks,
                notes_feel_notch=notes_effects.feel_notch if notes_effects else 0,
                notes_feel_words=notes_effects.feel_words if notes_effects else None,
                holiday_windows=holiday_windows,
                # Batch 311: Garmin's own HRV status, for the readiness candidates the
                # replay can force on (off in production, Decision #446).
                garmin_hrv_status=daily_metric.hrv_status if daily_metric else None,
                garmin_hrv_weekly_ms=(
                    float(daily_metric.hrv_weekly_avg_ms)
                    if daily_metric is not None and daily_metric.hrv_weekly_avg_ms is not None
                    else None
                ),
                garmin_hrv_baseline_low_ms=(
                    float(daily_metric.hrv_baseline_low_ms)
                    if daily_metric is not None and daily_metric.hrv_baseline_low_ms is not None
                    else None
                ),
            )
        )

    async def _long_ride_caps(
        self,
        user_id: uuid.UUID,
        subject_date: date,
        planned_workouts: Sequence[PlannedWorkout],
        graded: GradedVerdict,
        *,
        rest_day: Mapping[str, Any],
    ) -> tuple[list[LongRideCap], GradedVerdict]:
        """Today's long rides shortened towards his longest recent one (Batch 420), and the
        graded verdict with the one action that can change (``settle_caps``)."""

        # No ride in the last four weeks gives the shortest cap there is, so a day with
        # nothing to shorten even then costs no read of his rides.
        if rest_day.get("isRestDay") or not any(
            long_ride_cap(workout, 0) for workout in planned_workouts
        ):
            return [], graded
        longest = await load_longest_ride(self.session, user_id, subject_date)
        found = [
            cap
            for workout in planned_workouts
            if (cap := long_ride_cap(workout, longest)) is not None
        ]
        caps, changed = settle_caps(
            found,
            {
                action.session_id: action.action
                for action in graded.actions
                if action.session_id is not None
            },
        )
        if changed:
            graded = replace(
                graded,
                actions=tuple(
                    replace(
                        action,
                        action=changed[action.session_id],
                        detail="A tired morning: already shorter than the offer would be.",
                    )
                    if action.session_id in changed
                    else action
                    for action in graded.actions
                ),
            )
        return caps, graded

    async def _weather(self, user_id: uuid.UUID, subject_date: date) -> WeatherDaily | None:
        return cast(
            WeatherDaily | None,
            await self.session.scalar(
                select(WeatherDaily)
                .where(
                    WeatherDaily.user_id == user_id,
                    WeatherDaily.calendar_date == subject_date,
                )
                .order_by(desc(WeatherDaily.updated_at))
                .limit(1)
            ),
        )

    async def _overnight_temperature_rows(
        self,
        user_id: uuid.UUID,
        subject_date: date,
        timezone_name: str,
    ) -> list[TemperatureReading]:
        try:
            timezone = ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError:
            timezone = ZoneInfo("UTC")
        # The morning subject date is Garmin's wake date; the shared bedroom
        # helper accepts the date on which the night starts (Batch 92 #165).
        start_utc, end_utc = night_window(subject_date - timedelta(days=1), timezone)
        rows = (
            (
                await self.session.execute(
                    select(TemperatureReading)
                    .options(temperature_series_columns())
                    .where(
                        TemperatureReading.user_id == user_id,
                        TemperatureReading.captured_at_utc >= start_utc,
                        TemperatureReading.captured_at_utc < end_utc,
                    )
                    .order_by(TemperatureReading.captured_at_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)


def build_morning_user_prompt(context_packet: Mapping[str, Any]) -> str:
    # Batch 396: the stored morning less what the brief must not use (a sleep stage's age
    # band, the mean beside a median). The contract reads the packet itself.
    view = morning_model_view(context_packet)
    return (
        "Generate today's morning CheckMark analysis from this context packet.\n\n"
        f"{morning_output_contract_prompt(context_packet)}\n\n"
        "Context packet JSON:\n"
        f"{json.dumps(view, ensure_ascii=True, sort_keys=True, default=str)}"
    )


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _profile_packet(
    player: Profile,
    knowledge_base: Mapping[str, Any],
    effective_vo2max: float | None,
    vo2max_as_of_date: date | None,
    weight_kg: float | None,
    weight_as_of_date: date | None,
) -> dict[str, Any]:
    # Batch 177 (#257): overlay the live daily VO2max onto the static KB profile
    # number so the packet carries the real current value, not a hardcoded one.
    profile = knowledge_base.get("profile", {})
    athlete_profile = dict(profile) if isinstance(profile, Mapping) else {}
    if effective_vo2max is not None:
        athlete_profile["vo2max"] = effective_vo2max
    # Batch 253 (DS237-09): ``userId``, ``latitude`` and ``longitude`` are gone.
    # No system prompt referenced any of them and the weather is already resolved
    # into ``environment.weather`` before the packet is built, so every morning
    # brief was sending a third party Mark's precise home location — twice, see
    # ``_weather_packet`` — plus a stable cross-request correlator, attached to his
    # sleep times, HRV and body weight. The packet is also stored in
    # ``analyses.context_packet``, so it was in every archive and every export.
    # ``displayName`` stays: the coach addresses him by name.
    return {
        "displayName": player.display_name,
        "timezone": player.timezone,
        "athleteProfile": athlete_profile,
        "vo2maxAsOfDate": vo2max_as_of_date.isoformat() if vo2max_as_of_date else None,
        "weightKg": weight_kg,
        "weightAsOfDate": weight_as_of_date.isoformat() if weight_as_of_date else None,
        "weightOnFile": weight_kg is not None,
    }


def _training_load_signal(
    daily_metric_packet: Mapping[str, Any] | None,
) -> dict[str, float | int | None]:
    """Extract only the load inputs allowed to harden the verdict."""
    packet = daily_metric_packet or {}
    return {
        "acuteChronicLoadRatio": _coerce_float(packet.get("acuteChronicLoadRatio")),
        "recoveryTimeMin": _coerce_int(packet.get("recoveryTimeMin")),
    }


def _sleep_packet(
    row: Sleep | None,
    age_adjusted_sleep_score: int | None,
    timezone_name: str,
) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "calendarDate": row.calendar_date.isoformat(),
        "sleepStartUtc": _dt(row.sleep_start_utc),
        "sleepEndUtc": _dt(row.sleep_end_utc),
        # Batch 91 (#164): local wall-clock bed/wake for the read to state verbatim,
        # alongside the *Utc fields — so BST 00:17Z renders 01:17, never raw UTC.
        "sleepStartLocal": _local_clock(row.sleep_start_utc, timezone_name),
        "sleepEndLocal": _local_clock(row.sleep_end_utc, timezone_name),
        "score": row.score,
        "ageAdjustedScore": age_adjusted_sleep_score,
        "qualifier": row.qualifier,
        "durationMin": _minutes(row.duration_sec),
        # Batch 142: name the two totals unambiguously. durationMin / timeAsleepMin
        # is Garmin sleepTimeSeconds — time *asleep*, already excluding
        # awakeSleepMin — while timeInBedMin is the bed->wake window. The model
        # previously mislabelled durationMin as "in bed" and then re-subtracted the
        # awake time to invent a bogus "actual sleep" figure; surfacing both totals,
        # explicitly labelled, removes that ambiguity (the prompt states each as given).
        "timeAsleepMin": _minutes(row.duration_sec),
        "timeInBedMin": _time_in_bed_min(row),
        "deepSleepMin": _minutes(row.deep_sleep_sec),
        "lightSleepMin": _minutes(row.light_sleep_sec),
        "remSleepMin": _minutes(row.rem_sleep_sec),
        "awakeSleepMin": _minutes(row.awake_sleep_sec),
        # Batch 399: the total the stage percentages are shares of. Asked to say what that
        # total is and given no figure for it, the brief gave the time asleep, which leaves
        # the awake minutes out, in 4 of the 39 sentences that named one (1 Aug to 2 Dec
        # 2026).
        "measuredSleepMin": _measured_sleep_min(row),
        "averageSpo2Pct": row.average_spo2_pct,
        "lowestSpo2Pct": row.lowest_spo2_pct,
        "averageRespiration": row.average_respiration,
        "restingHeartRateBpm": row.resting_heart_rate_bpm,
        "avgOvernightHrvMs": row.avg_overnight_hrv_ms,
        "hrvStatus": row.hrv_status,
        "avgSleepStress": row.avg_sleep_stress,
        "restlessMomentsCount": row.restless_moments_count,
        "bodyBatteryChange": row.body_battery_change,
    }


def _manual_entry_packet(row: ManualEntry) -> dict[str, Any]:
    return {
        "entryDate": row.entry_date.isoformat(),
        "entryAtUtc": _dt(row.entry_at_utc),
        "bpSystolic": row.bp_systolic,
        "bpDiastolic": row.bp_diastolic,
        "subjectiveScore": row.subjective_score,
        "subjectiveLabel": subjective_score_label(row.subjective_score),
        "rpe": row.rpe,
        "feel": row.feel,
        "supplements": row.supplements_json,
        "food": row.food_json,
        "sleepSetup": row.sleep_setup_json,
        # Batch 294: his answer to "Any symptoms today?"; null means not answered.
        "symptoms": row.symptoms,
        "notes": row.notes,
    }


def _planned_workout_packet(row: PlannedWorkout) -> dict[str, Any]:
    packet: dict[str, Any] = {
        "id": str(row.id),
        "planBlockId": str(row.plan_block_id) if row.plan_block_id else None,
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
    # Batch 217: how this session came to be on the calendar, in words rather
    # than in the app's own vocabulary. Omitted when the token is unrecognised —
    # ``source`` is not always a code constant (an imported plan supplies its
    # own), and silence is safer than a guess.
    basis = source_basis(row.source)
    if basis is not None:
        packet["basis"] = basis
    return packet


def _rest_day_context(
    planned_workouts: Sequence[PlannedWorkout],
    holiday_windows: Sequence[HolidayWindow],
    *,
    subject_date: date,
    inside_plan_week: bool = False,
) -> dict[str, Any]:
    """Describe whether today's plan is intentionally paused/resting.

    An explicit holiday window is authoritative even if a stale plan row was not
    versioned correctly. Outside a holiday, a non-empty day whose every active row
    is already ``skipped`` is also rest. Batch 313 (superseding Decision #171's
    "an empty plan stays unknown" inside a plan week): a day with no active session
    inside a week a plan block covers is a planned rest day. An empty day outside
    every plan week stays unknown, so the call says "No session planned".
    ``insidePlanWeek`` is stored so a reader knows the morning was graded with the
    rule; a morning stored before it is read with the rule from the plan blocks.
    """
    matching_windows = holiday_windows_covering_date(holiday_windows, subject_date)
    inside_holiday = bool(matching_windows)
    all_skipped = bool(planned_workouts) and all(
        workout.status == "skipped" for workout in planned_workouts
    )
    planned_rest = not planned_workouts and inside_plan_week
    reason = (
        "holiday"
        if inside_holiday
        else "all_skipped"
        if all_skipped
        else PLANNED_REST_REASON
        if planned_rest
        else None
    )
    return {
        "isRestDay": reason is not None,
        "reason": reason,
        "insideHolidayWindow": inside_holiday,
        "allPlannedWorkoutsSkipped": all_skipped,
        "insidePlanWeek": inside_plan_week,
        "holidayWindows": [
            {
                "startDate": window.start_date.isoformat(),
                "endDate": window.end_date.isoformat(),
                "isActive": window.is_active_on(subject_date),
            }
            for window in matching_windows
        ],
    }


def _breathwork_brief_packet(
    result: BreathworkBriefResult,
    subject_date: date,
) -> dict[str, Any]:
    week_start = subject_date - timedelta(days=6)
    sessions_this_week = sum(
        1 for session in result.recent_sessions if session.session_date >= week_start
    )
    return {
        "asOfDate": result.as_of_date.isoformat(),
        "sessions7d": sessions_this_week,
        "sessions4w": result.window_4w.session_count,
        "sessionsPerWeek4w": result.window_4w.sessions_per_week,
        "sessions12w": result.window_12w.session_count,
        "trend": result.trend,
        "trendReason": result.trend_reason,
        "advisoryOnly": True,
        "classificationInput": False,
    }


def _age_adjusted_sleep_score(
    sleep: Sleep | None,
    knowledge_base: Mapping[str, Any],
) -> int | None:
    """Age-adjusted sleep score, recomputed live from stored inputs.

    Batch 61 (#135): a real recompute against age bands via
    ``services/sleep_scoring`` replaces the flat Garmin "+4". Computed here at
    analysis time (never read back from the stored column) so the verdict always
    reflects the current logic + profile, even before the column is rewritten.
    """
    if sleep is None:
        return None
    profile = knowledge_base.get("profile", {})
    profile = profile if isinstance(profile, Mapping) else {}
    age = profile.get("age")
    sex = profile.get("sex")
    return compute_age_adjusted_sleep_score(
        garmin_score=sleep.score,
        factors_json=sleep.factors_json,
        deep_sleep_sec=sleep.deep_sleep_sec,
        light_sleep_sec=sleep.light_sleep_sec,
        rem_sleep_sec=sleep.rem_sleep_sec,
        awake_sleep_sec=sleep.awake_sleep_sec,
        age=int(age) if isinstance(age, int | float) else None,
        sex=sex if isinstance(sex, str) else None,
    )


def _baseline_comparison(baseline: MetricBaseline, current: float | int | None) -> dict[str, Any]:
    """The median/quartile/delta frame behind every "is this normal for him?" read.

    Batch 226: the metrics table and the closed-day whole-day-cost packet ask the
    same question of the same stored rows, so they share one definition of what a
    comparison *is* rather than each rounding its own delta. ``median`` is the
    centre wherever one exists — a skewed 84-night window makes the mean the
    weaker anchor — and falls back to it only when no median was computed.

    Batch 389: for a whole-number metric the usual is whole (half up), the range is
    whole and rounded inwards, and the difference is taken from the whole usual, so the
    brief, the metrics table and the coach read "69–82" and "your usual 68" rather than
    "69.75–83" and "67.5". This is the packet only: every rule has already read the
    stored row, and inward rounding keeps every whole-number reading on the same side
    of each edge.
    """
    key = baseline.metric_key
    median_value = whole_usual(key, baseline.median_value)
    lower, upper = whole_range(key, baseline.lower_quartile_value, baseline.upper_quartile_value)
    center = _first_not_none(median_value, baseline.mean_value)
    return {
        "baselineMedian": median_value,
        "baselineMean": baseline.mean_value,
        "deltaVsBaseline": (
            None if current is None or center is None else round(float(current) - float(center), 2)
        ),
        "lowerQuartile": lower,
        "upperQuartile": upper,
        "sampleCount": baseline.sample_count,
    }


def _metric_statements(
    sleep: Sleep | None,
    knowledge_base: Mapping[str, Any],
    baselines: Sequence[MetricBaseline],
) -> list[dict[str, Any]]:
    """Last night's covered figures, stated by ``metric_statements`` (Batch 282)."""
    profile = knowledge_base.get("profile", {})
    profile = profile if isinstance(profile, Mapping) else {}
    return metric_statements_packet(
        {"rem_sleep_pct": rem_sleep_pct_for_row(sleep) if sleep is not None else None},
        age=profile.get("age"),
        sex=profile.get("sex"),
        baselines=baselines,
    )


def _metrics_vs_baselines(
    daily_metric: DailyMetric | None,
    sleep: Sleep | None,
    baselines: Sequence[MetricBaseline],
    age_adjusted_sleep_score: int | None,
    day_aggregates: DayAggregates | None = None,
    closed_day_cost: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    # Batch 216/224: recovery reads (readiness, RHR, HRV) stay on the morning
    # row. Closed-day Body Battery charge/drain still come from the settled row.
    # Before that row exists, the partial morning window has one deliberately
    # asymmetric meaning: charge is the overnight recharge accumulated since
    # midnight, while drain is a part-day total that must not be compared with
    # a full-day baseline.
    settled_battery_source = (
        day_aggregates
        if day_aggregates is not None and day_aggregates.phase == DAILY_METRIC_PHASE_SETTLED
        else None
    )
    # The wake row is loaded whole for fitness age and the training fields, so
    # its coverage facts are read from the document already in memory (Batch 280).
    morning_battery_source = (
        DayAggregates.from_metric(daily_metric)
        if settled_battery_source is None
        and daily_metric is not None
        and daily_metric.phase == DAILY_METRIC_PHASE_MORNING
        else None
    )
    morning_charge = (
        morning_body_battery_charged(morning_battery_source)
        if morning_battery_source is not None
        else None
    )
    # Batch 230: Mark's ask. The drain row rendered an em dash plus a two-line
    # "wait until the day closes" note — the tallest row in a table headed "Last
    # night's metrics", carrying no value, and describing *today*. Batch 226.2's
    # constraint is real (the subject date's settled row does not exist at wake,
    # so today's drain is structurally uncomparable) but it applies only to
    # today: yesterday's settled row does exist, and `_yesterday_load_packet` has
    # already computed its drain. Reusing that value rather than re-deriving one
    # is what stops the table and the prose quoting different numbers for one day.
    closed_day_drain = (
        closed_day_cost.get("bodyBatteryDrained") if closed_day_cost is not None else None
    )
    closed_day_date = _parse_iso_date(
        closed_day_cost.get("calendarDate") if closed_day_cost is not None else None
    )
    current_values = {
        "sleep_score": sleep.score if sleep else None,
        "age_adjusted_sleep_score": age_adjusted_sleep_score,
        "readiness_score": daily_metric.readiness_score if daily_metric else None,
        "resting_heart_rate_bpm": _first_not_none(
            daily_metric.resting_heart_rate_bpm if daily_metric else None,
            sleep.resting_heart_rate_bpm if sleep else None,
        ),
        "body_battery_charge": (
            complete_body_battery_charged(settled_battery_source)
            if settled_battery_source is not None
            else morning_charge
        ),
        "body_battery_drain": (
            complete_body_battery_drained(settled_battery_source)
            if settled_battery_source is not None
            else closed_day_drain
        ),
        "average_spo2_pct": sleep.average_spo2_pct if sleep else None,
        "average_respiration": sleep.average_respiration if sleep else None,
        "hrv_7_day_avg_ms": daily_metric.hrv_weekly_avg_ms if daily_metric else None,
        # Batch 227: mirrors `metric_baselines.sample_values` exactly, so the
        # live value and the stored quartiles are the same measurement.
        "rem_sleep_pct": rem_sleep_pct_for_row(sleep),
    }
    rows: list[dict[str, Any]] = []
    for baseline in baselines:
        if baseline.metric_key in _DAY_COST_ONLY_METRICS:
            continue
        current = current_values.get(baseline.metric_key)
        row = {
            "metricKey": baseline.metric_key,
            "label": baseline.metric_label,
            "currentValue": current,
            **_baseline_comparison(baseline, current),
            "excludedSampleCount": baseline.excluded_sample_count,
            "reliabilityStartDate": (
                baseline.reliability_start_date.isoformat()
                if baseline.reliability_start_date
                else None
            ),
        }
        if baseline.metric_key == "rem_sleep_pct":
            # Batch 230: the denominator, in words, beside the number it divides
            # by — Batch 217's convention, and the half of 227.3 that never
            # shipped. The percentage is a share of measured sleep including time
            # awake, which is why it will never equal what Mark's own watch shows. Its age
            # band is on the Sleep page's stage table; Batch 415 took it off this one.
            row["basis"] = SLEEP_STAGE_PCT_BASIS
        if morning_battery_source is not None and baseline.metric_key == "body_battery_charge":
            if morning_charge is not None:
                row["basis"] = (
                    "Garmin's overnight charge accumulated from midnight to this morning's sync."
                )
            else:
                row["unavailableReason"] = (
                    "Garmin did not provide a usable overnight charge window for this "
                    "morning's sync."
                )
        if baseline.metric_key == "body_battery_drain" and settled_battery_source is None:
            if closed_day_drain is not None:
                row["basis"] = (
                    "Your last finished day"
                    + (f" ({_friendly_day(closed_day_date)})" if closed_day_date else "")
                    + " — drain is a whole-day figure, so it is shown once the day has closed."
                )
            elif morning_battery_source is not None:
                # Batch 224's withhold, unchanged, for the case it was written
                # for: no closed day to fall back to, so the only drain available
                # is a part-day total that must not meet a full-day baseline.
                row["unavailableReason"] = (
                    "This drain is still a part-day value at the morning sync; compare it with "
                    "your full-day baseline after the day closes."
                )
        rows.append(row)
    return rows


def centre_hrv_row_on_usual(
    rows: Sequence[Mapping[str, Any]], usual_ms: float | None
) -> list[dict[str, Any]]:
    """Centre the metrics table's HRV row on his usual HRV (Batch 317, Decision #450).

    The row compared Garmin's 7-day average with the median of his 7-day averages, a
    third "usual" beside the acute rail's median and the engine's mean. The average of
    his 7-day averages is, but for the window's ends, the average of his nights, so the
    row now centres on that one usual; its range stays where his 7-day average usually
    sits. With too few nights for a usual the row is left as it was.
    """

    centred: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if usual_ms is not None and item.get("metricKey") == "hrv_7_day_avg_ms":
            current = item.get("currentValue")
            item["baselineMedian"] = None
            item["baselineMean"] = usual_ms
            item["deltaVsBaseline"] = (
                round(float(current) - usual_ms, 2) if isinstance(current, int | float) else None
            )
        centred.append(item)
    return centred


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _friendly_day(value: date) -> str:
    """``2026-08-26`` as ``26 Aug`` — no leading zero, no platform-specific format."""
    return f"{value.day} {value.strftime('%b')}"


def _extract_fitness_age(raw_payload: Mapping[str, Any] | None) -> int | None:
    """Garmin's VO2max-derived fitness age, read from the stored daily payload.

    Lives in ``daily_metrics.raw_payload['max_metrics_vo2'][0].generic.fitnessAge``
    (the same payload ``garmin_sync`` already persists for VO2max), so no extra
    column or sync is needed. Defensive against missing/odd shapes.
    """
    if not isinstance(raw_payload, Mapping):
        return None
    payload = raw_payload.get("max_metrics_vo2")
    item = payload[0] if isinstance(payload, list) and payload else payload
    generic = _as_mapping(_as_mapping(item).get("generic"))
    value = generic.get("fitnessAge")
    return int(value) if isinstance(value, int | float) else None


def _age_comparison(
    daily_metric: DailyMetric | None,
    sleep: Sleep | None,
    knowledge_base: Mapping[str, Any],
    *,
    vo2max: float | None = None,
) -> dict[str, Any]:
    """Build the "vs the average for your age" packet (services/age_norms.py).

    Batch 225: ``vo2max`` is passed in rather than read off ``daily_metric``.
    The wake row never carries one (Garmin writes it after the day's activity),
    so reading the column dropped the VO2 max row out of ``ageComparison``
    entirely from July onward — silently, because ``build_age_comparison``
    drops a row for any metric it is given as ``None``. The frontend has had a
    dedicated code path for that row the whole time (``MetricComparisonTable``
    calls it out by name); it was simply never given anything to render.
    """
    profile = knowledge_base.get("profile", {})
    profile = profile if isinstance(profile, Mapping) else {}
    age = profile.get("age")
    sex = profile.get("sex")

    resting_hr = _first_not_none(
        daily_metric.resting_heart_rate_bpm if daily_metric else None,
        sleep.resting_heart_rate_bpm if sleep else None,
    )
    hrv = _first_not_none(
        daily_metric.hrv_weekly_avg_ms if daily_metric else None,
        daily_metric.hrv_last_night_avg_ms if daily_metric else None,
    )
    return build_age_comparison(
        age=int(age) if isinstance(age, int | float) else None,
        sex=sex if isinstance(sex, str) else None,
        vo2max=_first_not_none(vo2max, daily_metric.vo2max if daily_metric else None),
        resting_heart_rate_bpm=resting_hr,
        hrv_overnight_ms=hrv,
        fitness_age=_extract_fitness_age(daily_metric.raw_payload if daily_metric else None),
        duration_sec=sleep.duration_sec if sleep else None,
        deep_sleep_sec=sleep.deep_sleep_sec if sleep else None,
        light_sleep_sec=sleep.light_sleep_sec if sleep else None,
        rem_sleep_sec=sleep.rem_sleep_sec if sleep else None,
        awake_sleep_sec=sleep.awake_sleep_sec if sleep else None,
        restless_moments_count=sleep.restless_moments_count if sleep else None,
    ).to_dict()


# prose. Assembled from signals the packet already computes and frozen in
# verdict["todayActions"] — the same transport as swapSuggestion/weeklyMix — then
# rendered by the frontend TodayActions block. A workout action carries the real
# plannedWorkoutId so the frontend approves it through the existing rail; the approve
# affordance itself is gated live on delivery state in the UI (structured data
# durable, layout swappable).
_THERMAL_WARM_FLAGS = frozenset(
    {"thermal_disruption_likely", "thermal_disruption_watch", "precool_target_missed"}
)


def _eased_ride_detail(status: str, adjustment: Mapping[str, Any] | None = None) -> str:
    # Batch 303: describe the ride by the change made to it, not by the day's colour.
    # They were always the same until an easy day back after a fever, or an open chest
    # question, swapped a hard session for the easy spin on an Amber morning: the line
    # then read "Ease the hard intervals to ~60% FTP — full length" for a halved spin.
    transform = adjustment.get("verdict") if isinstance(adjustment, Mapping) else None
    if transform in {"Amber", "Red"}:
        status = str(transform)
    # Batch 296: the graded Amber eases only the hard work and keeps the full length.
    # Wording signed off by Craig on Mark's behalf, 29 Sep 2026.
    if isinstance(adjustment, Mapping) and adjustment.get("graded") is True and status == "Amber":
        adjusted_power = adjustment.get("adjustedWorkPowerPct")
        if isinstance(adjusted_power, int):
            return f"Ease the hard intervals to ~{adjusted_power}% FTP — full length."
    if isinstance(adjustment, Mapping):
        adjusted_min = adjustment.get("adjustedDurationMin")
        adjusted_power = adjustment.get("adjustedWorkPowerPct")
        if isinstance(adjusted_min, int) and isinstance(adjusted_power, int):
            if adjustment.get("keptAsEndurance"):
                # Batch 215: on Red this is now reachable too — an already-Zone-2
                # ride keeps its intensity, so the copy must stop calling it a
                # recovery substitution. Batch 252.4: this reads the endurance
                # path, not the narrower held-intensity flag, so a 68-75% ride
                # eased to the 67% anchor is still described as a shortened Zone 2.
                return (
                    f"Hold Zone 2 (~{adjusted_power}% FTP) but cut to {adjusted_min} min "
                    "— shorter, not harder."
                )
            if status == "Red":
                return (
                    f"Substitute recovery — no intervals, ~{adjusted_power}% FTP "
                    f"for {adjusted_min} min."
                )
            return f"Ease to ~{adjusted_power}% FTP and cut to {adjusted_min} min — no HIT/VO2."
    if status == "Red":
        return "Substitute recovery, mobility, or rest — no intervals."
    return "Cut duration 20-30%, ease hard intervals a zone, hold Zone 2, no HIT/VO2."


def _thermal_action(thermal_review: Mapping[str, Any]) -> dict[str, Any] | None:
    flags = thermal_review.get("flags")
    if not isinstance(flags, list) or not any(flag in _THERMAL_WARM_FLAGS for flag in flags):
        return None
    peak = thermal_review.get("indoorPeakC")
    target = thermal_review.get("targetPreCoolC")
    detail: str | None = None
    if isinstance(peak, int | float) and not isinstance(peak, bool):
        detail = f"Bedroom peaked at {peak:.1f}°C overnight"
        detail += (
            f" (pre-cool target {target:.0f}°C)."
            if isinstance(target, int | float) and not isinstance(target, bool)
            else "."
        )
    return {
        "kind": "thermal",
        "title": "Pre-cool the bedroom tonight",
        "detail": detail,
        "plannedWorkoutId": None,
        "targetDate": None,
        "href": "/environment",
    }


#: Batch 306: the two ways Mark can pick to ride a hard session on a tired morning, as
#: the variants the approve endpoint takes. Signed off by Craig on his behalf, 3 Oct 2026.
PICK_RIDE_CHOICES: tuple[dict[str, str], ...] = (
    {"variant": "zone2", "label": "Easy Zone 2"},
    {"variant": "tempo", "label": "Tempo"},
)


def _tired_choice_action(
    verdict: Mapping[str, Any], planned_workouts: Sequence[PlannedWorkout]
) -> dict[str, Any] | None:
    """Home's card for a tired morning's choice, or ``None`` (Batch 306).

    Until he picks, the planned session stays on Zwift: the card says so, because a
    card he ignores must not read as a ride already eased.
    """
    adjustment = verdict.get("verdictAdjustment")
    choice = adjustment.get("choice") if isinstance(adjustment, Mapping) else None
    ride = _todays_bike_workout(planned_workouts)
    if not isinstance(choice, Mapping) or ride is None or not isinstance(adjustment, Mapping):
        return None
    if choice.get("kind") == "pick":
        name = (ride.title or "the session").split(" (", 1)[0]
        return {
            "kind": "pick_ride",
            "title": f"How do you want to ride {name} today?",
            "detail": "Same length either way. If you pick neither, the planned session "
            "stays on Zwift.",
            "plannedWorkoutId": str(ride.id),
            "targetDate": None,
            "href": None,
            "choices": [dict(item) for item in PICK_RIDE_CHOICES],
        }
    if choice.get("kind") == "offer":
        shorter = adjustment.get("adjustedDurationMin")
        full = adjustment.get("plannedDurationMin")
        if not isinstance(shorter, int) or not isinstance(full, int):
            return None
        return {
            "kind": "approve_ride",
            "title": "Ride a shorter version?",
            "detail": f"{shorter} min instead of {full}, same Zone 2. Approve to upload it; "
            "otherwise ride as planned.",
            "plannedWorkoutId": str(ride.id),
            "targetDate": None,
            "href": None,
        }
    return None


def build_today_actions(
    *,
    verdict: Mapping[str, Any],
    planned_workouts: Sequence[PlannedWorkout],
    thermal_review: Mapping[str, Any],
    recommend_breathwork: bool,
    max_actions: int = 4,
) -> list[dict[str, Any]]:
    """Assemble the deterministic "Today" action list for the morning brief.

    Ordering follows the coaching priority: lead with the week swap (Mark's
    rearrange-first instinct, #139), then the eased-ride approval, then the sleep
    and thermal nudges. Every entry is scannable on its own and, where it references
    a workout, tappable through the rail the frontend already uses.
    """
    actions: list[dict[str, Any]] = []
    status = str(verdict.get("status") or "")

    swap = verdict.get("swapSuggestion")
    if isinstance(swap, dict) and swap.get("hardWorkoutId"):
        hard_day = swap.get("hardWeekday") or "the planned day"
        move_to = swap.get("moveToWeekday") or swap.get("moveToDate")
        bring_forward = swap.get("bringForwardTitle")
        actions.append(
            {
                "kind": "apply_swap",
                "title": (
                    f"Move {swap.get('hardTitle', 'the hard session')} from {hard_day} to {move_to}"
                ),
                "detail": (
                    f"Pull {bring_forward} forward to {hard_day}." if bring_forward else None
                ),
                "plannedWorkoutId": swap.get("hardWorkoutId"),
                "targetDate": swap.get("moveToDate"),
                "href": None,
            }
        )

    chronic_action = verdict.get("chronicAction")
    chronic_deload = (
        isinstance(chronic_action, Mapping)
        and chronic_action.get("triggered") is True
        and chronic_action.get("kind") == "deload_proposal"
    )
    # Batch 296: a ride is changed only when its session action says so, so there is an
    # eased ride to approve only when the packet carries one. Batch 308: every packet
    # this builds is the graded verdict's; the ladder's "any Amber eases the ride" is gone.
    # Batch 406: a Green morning carries one only when it eases a hard ride on one of his
    # first mornings home after a holiday, and it is offered as on Amber.
    eased = status in {"Amber", "Red", "Green"} and verdict.get("verdictAdjustment") is not None
    choice_action = _tired_choice_action(verdict, planned_workouts)
    if choice_action is not None:
        actions.append(choice_action)
    elif eased or chronic_deload:
        ride = _todays_bike_workout(planned_workouts)
        if ride is not None:
            actions.append(
                {
                    "kind": "approve_ride",
                    "title": (
                        "Approve today's eased ride" if eased else "Approve today's deload ride"
                    ),
                    "detail": (
                        _eased_ride_detail(status, verdict.get("verdictAdjustment"))
                        if eased
                        else "Sustained recovery strain: cut duration 25%, drop a zone, no HIT/VO2."
                    ),
                    "plannedWorkoutId": str(ride.id),
                    "targetDate": None,
                    "href": None,
                }
            )

    if recommend_breathwork:
        actions.append(
            {
                "kind": "sleep",
                "title": "Add a wind-down breathwork session tonight",
                "detail": WIND_DOWN_DETAIL,
                "plannedWorkoutId": None,
                "targetDate": None,
                "href": "/sleep",
            }
        )

    thermal = _thermal_action(thermal_review)
    if thermal is not None:
        actions.append(thermal)

    return actions[:max_actions]


# Batch 226: the whole-day-cost figures, mapped to the stored baseline that
# describes each one. Until Batch 415 drain was the only one of the three with a personal
# distribution. A figure with none stored still says *why* it is uncompared instead of
# leaving a bare number to be read as normal or abnormal at the model's discretion.
_WHOLE_DAY_COST_BASELINE_KEYS: tuple[tuple[str, str], ...] = (
    ("bodyBatteryDrained", "body_battery_drain"),
    ("allDayStressAvg", "stress_avg"),
    ("bodyBatteryEnd", "body_battery_end"),
)


#: Batch 415: compared where the brief says what yesterday cost, and only there. Neither is a
#: figure of last night, which is what the metrics table holds.
_DAY_COST_ONLY_METRICS: frozenset[str] = frozenset({"stress_avg", "body_battery_end"})


def _whole_day_cost_baselines(
    values: Mapping[str, float | int | None],
    baselines: Sequence[MetricBaseline],
) -> dict[str, dict[str, Any]]:
    """Join each finished-day figure to the stored baseline that describes it.

    Batch 226 closes the gap Mark reported: the figure reaches the read while the
    comparison never does. The metrics table cannot supply it — it renders from a
    packet built at wake, when the subject date's settled row does not exist yet,
    so its drain row is structurally uncomparable (Batch 224). This packet is the
    one place a *finished* day's cost is already known.

    A figure with no value is omitted entirely rather than carrying an empty
    comparison: an incomplete or unknown Garmin window already gates the value to
    ``None`` upstream, and a comparison of nothing is worse than silence. A figure
    with a value but no stored baseline says so, so the read can state the absence
    rather than implying the number is unremarkable.
    """
    by_key = {baseline.metric_key: baseline for baseline in baselines}
    out: dict[str, dict[str, Any]] = {}
    for packet_key, metric_key in _WHOLE_DAY_COST_BASELINE_KEYS:
        current = values.get(packet_key)
        if current is None:
            continue
        baseline = by_key.get(metric_key)
        if baseline is None:
            out[packet_key] = {
                "metricKey": metric_key,
                "unavailableReason": (
                    "The app has not computed a personal baseline for this figure, so there is "
                    "nothing to compare it against."
                ),
            }
            continue
        out[packet_key] = {
            "metricKey": metric_key,
            "label": baseline.metric_label,
            **_baseline_comparison(baseline, current),
        }
    return out


def _yesterday_load_packet(
    activities: Sequence[Activity],
    analyses: Sequence[Analysis],
    day_aggregates: DayAggregates | None = None,
    baselines: Sequence[MetricBaseline] = (),
) -> dict[str, Any]:
    coverage = day_aggregates.coverage if day_aggregates is not None else None
    cost_values: dict[str, float | int | None] = {
        "allDayStressAvg": (
            complete_stress_avg(day_aggregates) if day_aggregates is not None else None
        ),
        "bodyBatteryDrained": (
            complete_body_battery_drained(day_aggregates) if day_aggregates is not None else None
        ),
        "bodyBatteryEnd": (
            complete_body_battery_end(day_aggregates) if day_aggregates is not None else None
        ),
    }
    whole_day_cost: dict[str, Any] = {
        "calendarDate": (
            day_aggregates.calendar_date.isoformat() if day_aggregates is not None else None
        ),
        "allDayStressAvg": cost_values["allDayStressAvg"],
        "bodyBatteryDrained": cost_values["bodyBatteryDrained"],
        "bodyBatteryEnd": cost_values["bodyBatteryEnd"],
        "coverage": (
            coverage_packet(coverage)
            if coverage is not None
            else {
                "status": "unknown",
                "stressStatus": "unknown",
                "bodyBatteryStatus": "unknown",
                "asOfLocal": None,
            }
        ),
        "classificationImpact": "none",
    }
    whole_day_cost["baselines"] = _whole_day_cost_baselines(cost_values, baselines)
    if not activities:
        return {
            "activityCount": 0,
            "status": "none",
            "statusScope": "exercise_only",
            "totalTrainingLoad": 0,
            "totalDurationMin": 0,
            "hardestActivity": None,
            "postSessionAnalyses": [],
            "wholeDayCost": whole_day_cost,
        }

    def load_score(activity: Activity) -> float:
        return max(
            float(activity.training_load or 0),
            float(activity.aerobic_training_effect or 0) * 40,
            float(activity.anaerobic_training_effect or 0) * 45,
            float(activity.intensity_factor or 0) * 160,
        )

    total_load = round(sum(float(activity.training_load or 0) for activity in activities), 1)
    total_duration_min = round(
        sum(float(activity.duration_sec or 0) for activity in activities) / 60
    )
    max_aerobic_te = _max_optional(activity.aerobic_training_effect for activity in activities)
    max_anaerobic_te = _max_optional(activity.anaerobic_training_effect for activity in activities)
    max_intensity_factor = _max_optional(activity.intensity_factor for activity in activities)
    hardest = max(activities, key=load_score)
    status = _yesterday_load_status(
        total_training_load=total_load,
        max_aerobic_te=max_aerobic_te,
        max_anaerobic_te=max_anaerobic_te,
        max_intensity_factor=max_intensity_factor,
        total_duration_min=total_duration_min,
    )
    analyses_by_activity: dict[uuid.UUID, Analysis] = {}
    for analysis in analyses:
        if analysis.activity_id is not None and analysis.activity_id not in analyses_by_activity:
            analyses_by_activity[analysis.activity_id] = analysis

    return {
        "activityCount": len(activities),
        "status": status,
        "statusScope": "exercise_only",
        "totalTrainingLoad": total_load,
        "totalDurationMin": total_duration_min,
        "maxAerobicTrainingEffect": max_aerobic_te,
        "maxAnaerobicTrainingEffect": max_anaerobic_te,
        "maxIntensityFactor": max_intensity_factor,
        "hardestActivity": {
            "activityId": str(hardest.id),
            "name": hardest.activity_name,
            "type": hardest.activity_type,
            "durationMin": round(float(hardest.duration_sec or 0) / 60),
            "trainingLoad": hardest.training_load,
            "aerobicTrainingEffect": hardest.aerobic_training_effect,
            "anaerobicTrainingEffect": hardest.anaerobic_training_effect,
            "intensityFactor": hardest.intensity_factor,
        },
        "postSessionAnalyses": [
            {
                "activityId": str(activity.id),
                "analysisType": analyses_by_activity[activity.id].analysis_type,
                "summary": _analysis_summary(analyses_by_activity[activity.id]),
            }
            for activity in activities
            if activity.id in analyses_by_activity
        ],
        "wholeDayCost": whole_day_cost,
    }


def _yesterday_load_status(
    *,
    total_training_load: float,
    max_aerobic_te: float | None,
    max_anaerobic_te: float | None,
    max_intensity_factor: float | None,
    total_duration_min: int,
) -> str:
    if (
        total_training_load >= 150
        or (max_aerobic_te is not None and max_aerobic_te >= 3.5)
        or (max_anaerobic_te is not None and max_anaerobic_te >= 2.0)
        or (
            max_intensity_factor is not None
            and max_intensity_factor >= 0.85
            and total_duration_min >= 45
        )
    ):
        return "hard"
    if total_training_load >= 75 or total_duration_min >= 60:
        return "moderate"
    return "easy"


def _max_optional(values: Iterable[float | int | None]) -> float | None:
    present = [float(value) for value in values if value is not None]
    return max(present) if present else None


def _analysis_summary(analysis: Analysis) -> str:
    text = " ".join(analysis.output_markdown.split())
    return text[:500]


def _dt(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _local_clock(value: datetime | None, timezone_name: str) -> str | None:
    """Render a naive-UTC timestamp as the user's local wall-clock time ("01:17").

    Bed/wake times are stored naive-UTC; DST is handled by ZoneInfo so a BST night
    (00:17Z) reads 01:17 and a GMT night (07:31Z) reads 07:31. Batch 91 (#164)."""
    if value is None:
        return None
    try:
        timezone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        timezone = ZoneInfo("UTC")
    return value.replace(tzinfo=UTC).astimezone(timezone).strftime("%H:%M")


def _date_label(value: date) -> str:
    """Authoritative human header date, e.g. "Sunday 12 July 2026".

    Avoids the platform-specific %-d directive so it is portable. Batch 91 (#164)."""
    return f"{value.strftime('%A')} {value.day} {value.strftime('%B %Y')}"


def _minutes(seconds: int | None) -> int | None:
    return round(seconds / 60) if seconds is not None else None


def _measured_sleep_min(row: Sleep) -> int | None:
    """Measured sleep in minutes, deep + light + REM + awake: the stage percentages' total.

    Batch 399. The sum of each stage's own rounded minutes, as the sleep block lists them,
    so the figures the brief gives add up for him; the percentages divide by the same
    stages' seconds (``age_norms.measured_sleep_sec``), never more than two minutes away. A
    stage that was not recorded is left out, as the percentages leave it out; None when no
    stage was recorded.
    """

    stages = (row.deep_sleep_sec, row.light_sleep_sec, row.rem_sleep_sec, row.awake_sleep_sec)
    minutes = [round(seconds / 60) for seconds in stages if seconds is not None]
    return sum(minutes) if minutes else None


def _time_in_bed_min(row: Sleep) -> int | None:
    """Total time in bed (the bed->wake window), in minutes. Batch 142.

    Garmin's ``duration_sec`` (sleepTimeSeconds) is time *asleep* — it already
    excludes the awake window — so it must never be presented as time in bed.
    Prefer the actual bed->wake span; when a bed/wake timestamp is missing (or is
    non-sensical), fall back to summing asleep + awake + brief unmeasurable time so
    the model still gets a labelled in-bed total. Returns None only when neither a
    valid window nor any component total is available."""
    start = row.sleep_start_utc
    end = row.sleep_end_utc
    if start is not None and end is not None:
        window_sec = (end - start).total_seconds()
        if window_sec >= 0:
            return round(window_sec / 60)
    components = (row.duration_sec, row.awake_sleep_sec, row.unmeasurable_sleep_sec)
    if all(value is None for value in components):
        return None
    return round(sum(value or 0 for value in components) / 60)


def _first_not_none[T](*values: T | None) -> T | None:
    for value in values:
        if value is not None:
            return value
    return None

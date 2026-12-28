"""Weekly & monthly deep-review engine (Batch 20).

A periodic narrative deep-dive over the accumulated daily history — the way a
coach reviews a training block. Two halves, following the v3 boundary
(DECISIONS #81):

  * **20.1 Deterministic rollup packet.** ``compute_review_rollup`` aggregates a
    period's sleep, recovery/HRV/readiness, training load + adherence, morning
    verdicts and thermal/environment into a reproducible packet. It is a pure
    function over plain samples, so the maths is inspectable and unit-testable
    without a database. ``ReviewService`` is the thin DB wrapper that reads the
    rows, reuses the Batch 19 strength brief and Batch 17 insights, and attaches
    them to the packet.

  * **20.2 / 20.3 Claude review boundary.** The *narrative* (trends, wins,
    concerns, recommendations) is generated through the thin Anthropic Messages
    boundary reused from Batch 6 (#47) — ``prompt_version`` / ``model_name`` /
    raw response + markdown stored in ``analyses`` under ``analysis_type``
    ``weekly_review`` / ``monthly_review``. The boundary is fakeable in tests
    without ``ANTHROPIC_API_KEY``. The weekly and monthly variants share the
    rollup + boundary machinery, differing only in the period window.

Reviews are human/API-triggered (#71): ``preview`` assembles the packet and
never writes; ``run`` generates the narrative and records it, idempotent per
period. The narrative respects the data-quality guardrails carried in the packet
(no L/R balance, SpO2/HRV reliability window, wrist-HR strength excluded from
recovery). No new migration — outputs land in the existing ``analyses`` table.

Batch 413: a weekly review is given the week morning by morning (``review_week``), and
is read back against it once written (``review_check``).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final, Protocol, cast

import structlog
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.coaching import (
    Activity,
    Analysis,
    DailyMetric,
    KnowledgeBase,
    ManualEntry,
    MetricBaseline,
    PlanBlock,
    PlannedWorkout,
    Sleep,
    TemperatureReading,
    WeatherDaily,
)
from src.models.profile import Profile
from src.services.admin_alerts import KIND_BRIEF_CHECK, admin_alert
from src.services.anthropic_text import (
    configured_effort,
    configured_thinking,
    generate_anthropic_text,
)
from src.services.bulk_history_reads import (
    select_day_aggregates,
    temperature_series_columns,
    without_activity_raw_summary,
    without_daily_metric_raw_payload,
    without_sleep_raw_payload,
)
from src.services.coach_policy import (
    KNOWN_DISRUPTION_RULE,
    PACKET_FIELD_NAMES_RULE,
    RECORDED_DATA_HONESTY_RULE,
)
from src.services.cross_surface_agreement import (
    CROSS_SURFACE_AGREEMENT_RULE,
    alert_disagreements,
    brief_night_peaks,
    evaluate_agreement,
    period_bedroom_check,
)
from src.services.daily_loop import ANALYSIS_TYPE_MORNING
from src.services.daily_metric_coverage import DayAggregates, complete_body_battery_charged
from src.services.daily_metric_phase import (
    index_day_aggregates_by_date,
    index_morning_by_date,
)
from src.services.delivered_verdict import delivered_rows
from src.services.generation_requests import GenerationRequestInProgress
from src.services.holiday_pause import HolidayPauseService
from src.services.insights import EarlyWarningResult, FtpDriftResult, InsightsService
from src.services.night_thermal import NightIndoorPeak, night_indoor_peaks
from src.services.personal_baselines import baseline_band_packet, serialize_training_schedule
from src.services.plain_words_repair import (
    RepairCall,
    anthropic_repair_call,
    repair_statistics_words,
)
from src.services.progress_signal import WINDOW_DAYS as PROGRESS_WINDOW_DAYS
from src.services.progress_signal import (
    effort_from_check_in,
    hard_sessions_from_packets,
    last_ramp_test,
    progress_hold,
    progress_signal,
    rides_from_packets,
)
from src.services.prompt_metadata import prompt_system_hash
from src.services.provenance import (
    FIGURE_REVIEW_AVG_PEAK,
    FIGURE_REVIEW_DISRUPTION_NIGHTS,
    Provenance,
    provenance_packet,
)
from src.services.provenance import (
    threshold as provenance_threshold,
)
from src.services.provenance import (
    window as provenance_window,
)
from src.services.read_names import put_right_names
from src.services.recorded_disruptions import (
    REVIEW_LOOKBACK_DAYS,
    RecordedDisruptions,
    day_words,
    load_recorded_disruptions,
)
from src.services.review_check import (
    REVIEW_CHECK_KEY,
    read_back,
    repair_review,
    review_wording_leaks,
)
from src.services.review_week import (
    KeySessionRollup,
    causes_by_morning,
    early_warning_packet,
    key_session_packet,
    key_session_rollup,
    strength_packet,
    week_by_morning,
)
from src.services.sleep_scoring import age_adjusted_sleep_score_for_row
from src.services.strength_brief import StrengthBriefResult, StrengthBriefService
from src.services.symptom_check import (
    EASING_CHEST_FOLLOW_UP,
    EASING_CHEST_QUESTION,
    EASING_FEVER_FOLLOW_UP,
    EASING_FEVER_RETURN,
    plain_floor_reason,
)
from src.services.tonight_advice import AdviceNight, review_summary
from src.services.training_week import TrainingWeekService
from src.services.verdict_grading import RECOVERY_CLASS_TYPES, is_test_workout
from src.services.week_ahead import WeekAheadService
from src.services.workload_budget import workload_slot

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

# Batch 272: the packet gained crossSurfaceAgreement and the prompt embeds
# CROSS_SURFACE_AGREEMENT_RULE. Reviews are read unfiltered, so nothing is withdrawn.
# Batch 296: the packet gained keySessions and cautiousDays, the measure of whether
# caution is costing him training, and the prompt tells the review to report them.
# Unfiltered again: nothing is withdrawn.
# Batch 313: the review names his mornings in today's call's words (recovered, some
# fatigue, still recovering), never colours. Unfiltered: nothing is withdrawn, and no
# past review is regenerated.
# Batch 347: the packet gains recordedDisruptions (the review could not see a holiday at
# all), the review gives a recorded disruption first as the likely cause of a dip it
# covers (KNOWN_DISRUPTION_RULE, shared verbatim with the morning brief), Concerns becomes
# Worth watching, and it speaks in plain words: no quartiles, "n=", samples or field
# names. Unfiltered: nothing is withdrawn, and only what Craig chose in writing is
# regenerated; Sunday's job writes the next review at v12.
# Batch 319: the weekly packet drops the FTP proposed from watts per heartbeat across every
# ride and gains progressSignal (fitness drift from fixed-power rides only, and a "ready to
# progress" note that changes nothing; PROGRESS_SIGNAL_RULE). Unfiltered: nothing is
# withdrawn or regenerated. Merged before 320 (29 Oct), so 319 takes v13 and 320 takes v14.
# Batch 320: the weekly packet also gains tonightAdvice (what each cautious morning advised for
# that night, whether he said he did it, and the next morning's change), reported as weak
# evidence (TONIGHT_ADVICE_REVIEW_RULE). Also unfiltered; v13 -> v14.
# Batch 368.3 (FC360-04): strengthBrief counts loaded sessions and circuits apart, and the
# review gives frequency from the loaded ones. Unfiltered: nothing withdrawn or
# regenerated; the next review writes v15.
# Batch 367.2–.5: progressSignal's note says what happened and that the plan's next step
# looks right (no test or step up offered) and needs his efforts and a fitness drift that
# is not slipping; the drift and the sleep trend carry a noise floor; tonightAdvice
# reports only the difference between the nights he followed the advice and those he did
# not. Unfiltered: nothing withdrawn or regenerated; Sunday's job writes the next at v16.
# Batch 407.8 (Decision #534): the weekly packet gains symptomHold, a symptom that still
# held on his latest morning, and the week ahead waits on it (REVIEW_SYMPTOM_HOLD_RULE).
# Batch 413 (Decision #542): the weekly packet gains weekByMorning (each morning, and each
# measure across them) and loses the half-to-half comparison, which was read as a run through
# the week; his dumbbell sessions carry their own rate, apart from his circuits; key sessions
# go by the plan's own type, each with its state; causes are in plain words; the evening
# advice is the next mornings' own averages; and the note about an old spreadsheet's Duration
# column, which no review reads, is no longer sent. The written review is read back against
# the packet (``review_check``). Unfiltered: nothing is withdrawn or regenerated; the next
# Sunday's review is the first at v18.
PROMPT_VERSION = "reviews-v18-2026-12-28"
PACKET_VERSION = 5

PERIOD_WEEKLY = "weekly"
PERIOD_MONTHLY = "monthly"
VALID_PERIODS = (PERIOD_WEEKLY, PERIOD_MONTHLY)

ANALYSIS_TYPE_WEEKLY = "weekly_review"
ANALYSIS_TYPE_MONTHLY = "monthly_review"
_ANALYSIS_TYPE_BY_PERIOD = {
    PERIOD_WEEKLY: ANALYSIS_TYPE_WEEKLY,
    PERIOD_MONTHLY: ANALYSIS_TYPE_MONTHLY,
}

#: Batch 367.3 (ST363-09): one night's sleep score varies by this much (112 home nights,
#: Jun–Nov 2026). Three nights against four then differ by 8 points on noise alone, and
#: the old 5% rule called a trend on 63% of shuffled weeks. A half-to-half change must
#: clear TREND_NOISE_SE standard errors: about 16 points for a week, 7 for a month.
SLEEP_SCORE_NIGHT_SD = 10.4
TREND_NOISE_SE = 1.96

# Indoor temperature at/above this is treated as a thermal-disruption night
# (matches the morning-analysis default; the sleep protocol KB can refine it).
THERMAL_DISRUPTION_C = 20.0

#: Batch 313: the review counts his mornings in the words Home and the brief use (signed
#: off by Craig on Mark's behalf, 4 Oct 2026), never as colours.
REVIEW_MORNINGS_RULE = """Speak to Mark about his mornings in today's call's words, never
in colours. rollup.verdicts counts them: green mornings are recovered, amber some fatigue
and red still recovering, so write, for example,
"Mornings: 3 recovered · 2 some fatigue · 2 still recovering", and call a rest day a rest
day. The same holds for rollup.cautiousDays. Never write Green, Amber, Red or verdict to
him."""

#: Batch 347: the plain words v26 gave the chat (Decision #426). The 18 Oct 2026 review
#: still showed Mark an internal field name, quartiles, "n=" counts and a percentage over
#: samples; the instruction to cite "sample counts" on every trend claim was the source.
REVIEW_PLAIN_WORDS_RULE = """Write to Mark in plain training words, and as "you" from start
to finish, the Bottom line included: the packet and these rules name him in the third
person, but the review never calls him "he", "his" or "Mark". The span from a
personalBaselines lowerQuartile to its upperQuartile is his usual range: say "below your
usual range" or "higher than usual for you", never quartiles, percentiles, medians or
standard deviations. Say in words how many mornings, nights or rides a figure rests on
("over four mornings"), never "n=" or "samples", and give a change as a plain figure
("about 3% lower across 23 rides"). Say what a count or a status found rather than its
label: "one morning the plan held as written", never heldDays.
Never write deterministic, verdict, divergence, conforming, UTC, Green, Amber or Red."""

#: Batch 319: how the review reads the progress signal. Batch 367.2–.3: the note no longer
#: offers a test or a step up, and a drift inside its line is steady.
PROGRESS_SIGNAL_RULE = """progressSignal is how his fitness is moving, read only from rides
at a fixed power in ERG: fitnessDrift compares his heart rate at the same watts over the
last four weeks with the four before (improving, steady, slipping, or not enough rides); a
change smaller than fitnessDrift.lineBpm is steady, so never call it a rise or a fall.
Report it in one sentence with its numbers, and never estimate or propose an FTP from any
ride: only a ramp test sets his FTP. When readyToProgress is true, give progressSignal.note
word for word as its own sentence; it changes nothing, so never say the plan or his FTP
has changed, and never suggest a test or a step up from it. When it is false, do not
suggest more."""
#: Batch 320: what each cautious morning advised for that night, and whether it helped.
#: Batch 413: the next mornings' own averages, not a difference between changes.
TONIGHT_ADVICE_REVIEW_RULE = """tonightAdvice, when present, is what this week's cautious
mornings advised for that night (byAdvice), how many nights he said he did it, and, only
when comparable is true, nextMornings: the average sleep score and HRV on the mornings after
the nights he did it (didIt) and after the nights he did not (didNot), each with its number
of nights. When comparable is true, report it in one or two sentences as what happened this
week, giving both averages as they are with both numbers of nights, never a difference
worked out from them, and say plainly that it is weak evidence: a few nights, his own answer,
and many other things change night to night. Never say the advice works or does not, and
never recommend from it alone. When comparable is false, say only how many nights were
advised and answered."""

#: Batch 413: the review had averages and two halves of a week, and told him a measure "kept
#: falling" in a week that had turned days before.
REVIEW_WEEK_RULE = """weekByMorning, in a weekly review, is the week itself and the only
source for how a reading moved across it. mornings lists every morning in order; measures
gives each measure's average, his own usual range for it and where the average sits against
that range (averageSits), with its lowest, highest and latest morning. For each measure worth
a line, say where the week's average sat against his usual range, then how the week moved,
from the mornings themselves: the low or the high with its weekday, and what came after it.
Say a measure kept falling or kept rising only when its latestRun says so, and only from
latestRun's since; when latestRun is null it went up and down or hardly moved, so never write
that it kept sliding, drifted lower or climbed through the week. Give each usual range beside
its own measure and exactly as usualRange has it, never the bottom of one with the top of
another. His usual HRV range is a range of weekly averages, so it is the week's average that
sits inside or outside it, never one night. trendEvidence, in a monthly review, compares the
two halves of the month: say what each half averaged, never that a reading kept moving."""

#: Batch 413: sits beside KNOWN_DISRUPTION_RULE, which the morning brief shares word for word.
#: Five of the seven reviews from 1 Nov to 27 Dec 2026 told him nothing on record explained a
#: dip or a cautious morning, three of them while naming a cause the app had stored.
REVIEW_CAUSES_RULE = """rollup.cautiousDays.byCause says on how many cautious mornings each
thing was off, and in a weekly review whatWasOff names it for each morning. Explain a
cautious morning, or a run of them, first by what was off on it, the most frequent first:
"training load was off on four of the five". Training load, his sleep, how he felt and a
symptom he reported are reasons; HRV and resting heart rate are how his body took them. When
a disruption on record covers those mornings it is still the most likely cause behind them:
say both. When none does, raise the dip by what was off, never by saying that no holiday,
travel or illness covers it. "not recorded" means the app kept no cause for that morning.
Never write that nothing on record explains a reading or a morning, that it is unexplained or
that it has no clear cause: when neither whatWasOff nor recordedDisruptions says why a reading
moved, say how it moved and leave it there."""

#: Batch 413: an easy ride with sprints was counted as a missed threshold session.
REVIEW_KEY_SESSIONS_RULE = """rollup.keySessions counts his key sessions up to the day of the
review, by the plan's own type: VO2, sweet spot, long rides and any test. An easy ride with
sprints is not one, and there is no "threshold-type" session. Say how many he completed of
how many were planned. In a weekly review sessions lists each with its day and state: done
(riddenMin against plannedMin), skipped, not done, still to come, or not in yet. Name each
one skipped or not done, by its day, with rodeThatDayMin, when it is there, as what he rode
that day instead. Not in yet is planned for the day you are writing on, whose ride may not
have come through, and is in neither count: say how long he rode that day when
rodeThatDayMin is there, otherwise that it is not in yet, and never that he missed it."""

#: Batch 413: the all-strength rate counted his circuits, and reached him as dumbbell work.
REVIEW_STRENGTH_RULE = """strengthBrief.loaded is his dumbbell sessions and
strengthBrief.circuits his bodyweight circuits; never add the two together or give a rate for
both. How often he lifts is loaded's own figures: lastFourWeeks, and perWeekLastFortnight
against perWeekFortnightBefore. In a weekly review daysThisWeek lists the days he did each
kind (use no other days), and plannedThisWeek and plannedNextWeek the dumbbell sessions his
plan asks for. Call the circuits movement maintenance, never strength building."""

#: Batch 413: a review left out an early warning that had fired, and nothing noticed.
REVIEW_EARLY_WARNING_RULE = """When insights.earlyWarning.fired is true, say so in one plain
sentence under Worth watching, calling it an early warning and naming the readings in
falling: a sign to watch, never a diagnosis. When it is false, never mention it."""

#: Batch 407.8: the 13 Dec review walked through the week ahead while a fever's floor and
#: its follow-up still held, because the packet never carried them. More caution only.
REVIEW_SYMPTOM_HOLD_RULE = """symptomHold, when present, is a symptom that still held on
his latest morning (morning), and the week ahead waits on it. Kind floor is the symptom he
reported that morning (label) and the training it allows (planLine); fever_follow_up and
chest_follow_up mean Home asks him each morning until he says it has gone (for the chest,
also that he has spoken to his GP or 111), and riding stays easy until then;
chest_question means Home is waiting for his answer about a possible chest or heart
symptom; fever_return is his easy days back after a fever, which run to easyUntil. While
it holds, open the forward-looking part by saying that every session planned for the week
ahead waits on it (for fever_return, the sessions up to easyUntil, by its weekday), in the
app's own words where it gives them (reason, planLine), and present no session it covers
as going ahead as written. Never say when it will clear, and never decide for him whether
it has."""

#: Batch 413: with a no-training floor and Home's follow-up both open, a trial review said
#: training "stays easy" until it cleared. Stated apart from the rule above, whose words
#: Craig signed off in Batch 407. More caution only.
REVIEW_SYMPTOM_FLOOR_RULE = """When symptomHold.kind is floor, its own words (planLine, or
reason when there is no planLine) are all it allows until he says the symptom has gone, even
when openFollowUps shows Home is asking about it too. Where they say no training, never write
that training or riding stays easy or light until then: it does not happen at all."""

SYSTEM_PROMPT = f"""You are CheckMark, a private endurance and sleep coach \
writing a periodic training-block review.
Use only the supplied deterministic rollup packet. Follow every data-quality \
guardrail in the packet. {RECORDED_DATA_HONESTY_RULE} Start with one \
short sentence in the exact form **Bottom line:** <the single \
most important conclusion of this period>. This is the conclusion Mark will \
receive proactively, so it must say what changed or mattered; never announce \
that a review is ready. Then write \
markdown with four bolded sections — \
**Trends**, **Wins**, **Worth watching**, and **Recommendations** — each a short \
bullet list grounded in the packet's numbers. Worth watching holds only what is \
still a concern once recordedDisruptions is taken into account, never a dip a \
recorded disruption explains (that belongs under Trends, with its cause); when \
nothing is, say so in one line. Never mention left/right power balance. \
Treat wrist-HR strength sessions as excluded from recovery/verdict decisions. \
When a figure rests on few mornings or \
nights, or coverage is incomplete, say so rather than overstating a trend. Treat \
sourceState and \
zeroInterpretation fields as binding: never say strength has stopped, planned \
sessions were zero, or adherence was poor when the packet says the source was \
absent or not tracked. Recommendations must be concrete and actionable for the \
coming period. Interpret readiness, HRV, and resting HR against \
personalBaselines before using alarming words such as eroding. Any claim that \
something rose or fell must give the packet's own figures and say in words how many \
mornings or nights they rest on. Respect \
trainingSchedule rest days before recommending an additional recovery day, but \
treat trainingSchedule as the usual routine only — never as evidence that a \
session happened or that it happened on a nominal weekday. For a weekly review, \
ground plan changes and completed-session history strictly in \
trainingWeekSoFar: planned is the final active schedule, changes is the explicit \
action audit, and executed Garmin activities are the only completion truth. \
Never credit a moved-away, skipped, removed, or merely planned session as \
executed. For a weekly review, also use weekAhead to add a short forward-looking \
part: say what the coming Monday-Sunday week asks of him, which planned day is \
hardest, which previous night protects it, whether the week is build/recovery/\
taper/consolidation, and what the week's own mix targets still need. A \
recovery, taper, or consolidation week is deliberate structure; any target=0 \
bucket is not a shortfall. Read weekAhead.periodisation when it is available. \
focusWeek is where the coming week stands: say it as "week 3 of your 8-week plan, the \
first of three build weeks", from planWeek, planWeeks, weekOfRun, runWeeks and kind, and \
never call planWeek a week of the block. When focusBuildRun is present, state its exact \
position — for example, week 5 of an unbroken build run — and name the missing recovery \
week behind any unacknowledged divergence. Treat an acknowledged divergence as deliberate and \
do not re-raise it as a concern. Describe structural consistency, never claim \
that periodisation alone caused a recovery change. This forward guidance is \
explanatory only: never \
directly propose, approve, move, skip, or change a workout, and never alter the \
deterministic Green/Amber/Red verdict or safety floors. When trainingWeekSoFar \
is absent, use the deterministic rollup for history and still never reconstruct \
it from trainingSchedule. rollup.keySessions and rollup.cautiousDays together measure \
whether caution is costing him training: report both plainly.

{REVIEW_WEEK_RULE}

{REVIEW_KEY_SESSIONS_RULE}

{REVIEW_STRENGTH_RULE}

{REVIEW_MORNINGS_RULE}

{REVIEW_PLAIN_WORDS_RULE}

{PACKET_FIELD_NAMES_RULE}

{KNOWN_DISRUPTION_RULE}

{REVIEW_CAUSES_RULE}

{REVIEW_EARLY_WARNING_RULE}

{PROGRESS_SIGNAL_RULE}
{TONIGHT_ADVICE_REVIEW_RULE}

{REVIEW_SYMPTOM_HOLD_RULE}
{REVIEW_SYMPTOM_FLOOR_RULE}

{CROSS_SURFACE_AGREEMENT_RULE}"""


class ReviewError(RuntimeError):
    """Raised when a review narrative cannot be generated."""


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Period windows (calendar-aligned, deterministic → idempotent per period)
# ---------------------------------------------------------------------------


def resolve_period_window(period: str, as_of: date) -> tuple[date, date]:
    """Return the ``(period_start, period_end)`` window for ``period``.

    Weekly is the ISO week (Mon–Sun) containing ``as_of``; monthly is the
    calendar month containing ``as_of``. Calendar alignment gives a stable
    ``subject_date`` (the period start) so ``run`` is idempotent per period.
    """
    if period == PERIOD_WEEKLY:
        start = as_of - timedelta(days=as_of.weekday())
        return start, start + timedelta(days=6)
    if period == PERIOD_MONTHLY:
        start = as_of.replace(day=1)
        if start.month == 12:
            next_month = start.replace(year=start.year + 1, month=1)
        else:
            next_month = start.replace(month=start.month + 1)
        return start, next_month - timedelta(days=1)
    raise ValueError(f"Unknown review period: {period!r}")


def _review_generation_lock_key(user_id: uuid.UUID, period: str, period_start: date) -> int:
    """Stable PostgreSQL advisory-lock key for one review artifact."""
    digest = hashlib.sha256(
        f"review:{user_id}:{period}:{period_start.isoformat()}".encode()
    ).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


# ---------------------------------------------------------------------------
# Plain rollup inputs (no DB dependency — testable as pure values)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReviewDay:
    day: date
    sleep_score: int | None = None
    age_adjusted_sleep_score: int | None = None
    sleep_duration_min: int | None = None
    deep_sleep_min: int | None = None
    rem_sleep_min: int | None = None
    hrv_ms: float | None = None
    readiness_score: int | None = None
    resting_hr_bpm: int | None = None
    body_battery_charged: int | None = None
    verdict: str | None = None


@dataclass(frozen=True)
class ReviewActivity:
    day: date
    activity_type: str
    duration_min: int | None = None
    training_load: float | None = None


@dataclass(frozen=True)
class ReviewAdherence:
    day: date
    status: str | None


@dataclass(frozen=True)
class ReviewThermalNight:
    day: date
    indoor_peak_c: float | None = None
    # Batch 268: this is ``weather_daily.overnight_low_c`` — the *outdoor* low,
    # which the 20 Sep review narrated as Mark's bedroom ("avg overnight low
    # 12.6 °C" against real bedroom lows of 17.1–18.6 °C). The name now says
    # which side of the window it was measured on.
    outdoor_overnight_low_c: float | None = None
    # ``"sleep"`` when the peak is bounded by the hours he was recorded asleep,
    # ``"night_fallback"`` when only the 21:30–09:00 clock window was available.
    indoor_window_source: str | None = None


# ---------------------------------------------------------------------------
# Rollup result dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrendEvidence:
    metric_key: str
    first_half_mean: float | None
    second_half_mean: float | None
    delta: float | None
    first_half_count: int
    second_half_count: int
    min_absolute_delta: float
    trend: str


@dataclass(frozen=True)
class SleepRollup:
    nights: int
    avg_score: float | None
    avg_age_adjusted_score: float | None
    avg_duration_min: float | None
    avg_deep_min: float | None
    avg_rem_min: float | None
    trend: str  # increasing | stable | decreasing | insufficient_data
    trend_evidence: TrendEvidence


@dataclass(frozen=True)
class RecoveryRollup:
    days: int
    avg_hrv_ms: float | None
    avg_readiness: float | None
    avg_resting_hr_bpm: float | None
    avg_body_battery_charged: float | None
    trend: str
    trend_evidence: TrendEvidence


@dataclass(frozen=True)
class LoadRollup:
    activity_count: int
    total_load: float
    total_duration_min: int
    by_type: dict[str, float]


@dataclass(frozen=True)
class AdherenceRollup:
    planned_count: int
    captured_count: int
    status_counts: dict[str, int]


@dataclass(frozen=True)
class VerdictRollup:
    green: int
    amber: int
    red: int
    total: int


@dataclass(frozen=True)
class CautiousDayRollup:
    """Amber and Red mornings, by what caused them (Batch 296.6)."""

    cautious_days: int
    held_days: int
    by_cause: dict[str, int]


@dataclass(frozen=True)
class ThermalRollup:
    nights: int
    avg_indoor_peak_c: float | None
    # Outdoor. See ``ReviewThermalNight.outdoor_overnight_low_c``.
    avg_outdoor_overnight_low_c: float | None
    disruption_nights: int
    # How many of ``nights`` were measured over the real sleep window, and how
    # many fell back to the clock. A rollup that cannot say this invites the
    # narrative to treat a fallback night as a measured one.
    nights_from_sleep_window: int
    nights_from_clock_fallback: int
    # Batch 273: the working behind the two figures Mark disputed on 7-13 Sep -
    # the average peak and the disruption count - carried beside them rather than
    # reconstructed from the narrative.
    provenance: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ReviewRollup:
    period: str
    period_start: date
    period_end: date
    day_count: int
    sleep: SleepRollup
    recovery: RecoveryRollup
    training_load: LoadRollup
    adherence: AdherenceRollup
    verdicts: VerdictRollup
    thermal: ThermalRollup
    # Batch 272: the pre-publication check of the rollup's figures against the same
    # quantities derived the brief's way. Filled by ``ReviewService``, which holds the
    # rows; the pure rollup has nothing to compare against.
    cross_surface_agreement: dict[str, Any] = field(default_factory=dict)
    # Batch 296.6: filled by ``ReviewService`` from the plan and the morning reads.
    key_sessions: KeySessionRollup | None = None
    cautious_days: CautiousDayRollup | None = None
    # Batch 413: the days themselves and the morning read he was given on each, for the
    # weekly packet's ``weekByMorning``.
    days: tuple[ReviewDay, ...] = ()
    morning_reads: Mapping[date, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Aggregation helpers (pure)
# ---------------------------------------------------------------------------


def _avg(values: Sequence[float | int | None], *, ndigits: int = 1) -> float | None:
    present = [float(v) for v in values if v is not None]
    if not present:
        return None
    return round(sum(present) / len(present), ndigits)


def _half_trend_evidence(
    days: Sequence[ReviewDay],
    key: str,
    *,
    higher_is_better: bool = True,
    min_each_half: int = 2,
    min_absolute_delta: float = 0.0,
    noise_sd: float | None = None,
) -> TrendEvidence:
    """Compare the first vs second half of the window for ``key``.

    Deterministic and DB-free. Needs at least ``min_each_half`` present values
    in *each* half to judge a direction, otherwise ``insufficient_data``.
    Batch 367.3: with ``noise_sd`` (one night's spread) the line is also
    :data:`TREND_NOISE_SE` standard errors of the half-to-half difference.
    """
    ordered = sorted(days, key=lambda d: d.day)
    mid = len(ordered) // 2
    first = [getattr(d, key) for d in ordered[:mid]]
    second = [getattr(d, key) for d in ordered[mid:]]
    first_present = [float(v) for v in first if v is not None]
    second_present = [float(v) for v in second if v is not None]
    if len(first_present) < min_each_half or len(second_present) < min_each_half:
        return TrendEvidence(
            metric_key=key,
            first_half_mean=None,
            second_half_mean=None,
            delta=None,
            first_half_count=len(first_present),
            second_half_count=len(second_present),
            min_absolute_delta=min_absolute_delta,
            trend="insufficient_data",
        )
    first_mean = sum(first_present) / len(first_present)
    second_mean = sum(second_present) / len(second_present)
    absolute_delta = second_mean - first_mean
    if noise_sd is not None:
        noise = noise_sd * (1 / len(first_present) + 1 / len(second_present)) ** 0.5
        min_absolute_delta = round(max(min_absolute_delta, TREND_NOISE_SE * noise), 1)
    if abs(absolute_delta) <= min_absolute_delta:
        trend = "stable"
    elif first_mean == 0:
        trend = "stable"
    else:
        change = absolute_delta / abs(first_mean)
        if abs(change) <= 0.05:
            trend = "stable"
        else:
            rising = change > 0
            improving = rising if higher_is_better else not rising
            trend = "increasing" if improving else "decreasing"
    return TrendEvidence(
        metric_key=key,
        first_half_mean=round(first_mean, 1),
        second_half_mean=round(second_mean, 1),
        delta=round(absolute_delta, 1),
        first_half_count=len(first_present),
        second_half_count=len(second_present),
        min_absolute_delta=min_absolute_delta,
        trend=trend,
    )


def _half_trend(
    days: Sequence[ReviewDay],
    key: str,
    *,
    higher_is_better: bool = True,
    min_each_half: int = 2,
    min_absolute_delta: float = 0.0,
) -> str:
    return _half_trend_evidence(
        days,
        key,
        higher_is_better=higher_is_better,
        min_each_half=min_each_half,
        min_absolute_delta=min_absolute_delta,
    ).trend


def compute_review_rollup(
    days: Sequence[ReviewDay],
    activities: Sequence[ReviewActivity],
    adherence: Sequence[ReviewAdherence],
    thermal: Sequence[ReviewThermalNight],
    *,
    period: str,
    period_start: date,
    period_end: date,
    planned_count: int,
    thermal_disruption_c: float = THERMAL_DISRUPTION_C,
) -> ReviewRollup:
    """Aggregate a period's daily samples into a deterministic rollup.

    Pure function over plain samples — no DB, no LLM — so every average, count
    and trend is reproducible and unit-testable.
    """
    sleep_nights = [
        d for d in days if d.sleep_score is not None or d.sleep_duration_min is not None
    ]
    # Batch 367.3 (ST363-09): a half-to-half sleep change is called only past its noise.
    sleep_trend = _half_trend_evidence(
        days, "sleep_score", higher_is_better=True, noise_sd=SLEEP_SCORE_NIGHT_SD
    )
    sleep = SleepRollup(
        nights=len(sleep_nights),
        avg_score=_avg([d.sleep_score for d in days]),
        avg_age_adjusted_score=_avg([d.age_adjusted_sleep_score for d in days]),
        avg_duration_min=_avg([d.sleep_duration_min for d in days]),
        avg_deep_min=_avg([d.deep_sleep_min for d in days]),
        avg_rem_min=_avg([d.rem_sleep_min for d in days]),
        trend=sleep_trend.trend,
        trend_evidence=sleep_trend,
    )

    recovery_days = [d for d in days if d.hrv_ms is not None or d.readiness_score is not None]
    recovery_trend = _half_trend_evidence(
        days,
        "readiness_score",
        higher_is_better=True,
        min_absolute_delta=4.0,
    )
    recovery = RecoveryRollup(
        days=len(recovery_days),
        avg_hrv_ms=_avg([d.hrv_ms for d in days]),
        avg_readiness=_avg([d.readiness_score for d in days]),
        avg_resting_hr_bpm=_avg([d.resting_hr_bpm for d in days]),
        avg_body_battery_charged=_avg([d.body_battery_charged for d in days]),
        trend=recovery_trend.trend,
        trend_evidence=recovery_trend,
    )

    by_type: dict[str, float] = {}
    total_load = 0.0
    total_duration = 0
    for activity in activities:
        load = float(activity.training_load or 0.0)
        total_load += load
        total_duration += int(activity.duration_min or 0)
        by_type[activity.activity_type] = round(by_type.get(activity.activity_type, 0.0) + load, 2)
    load_rollup = LoadRollup(
        activity_count=len(activities),
        total_load=round(total_load, 2),
        total_duration_min=total_duration,
        by_type=by_type,
    )

    status_counts: dict[str, int] = {}
    captured = 0
    for row in adherence:
        if row.status is None:
            continue
        captured += 1
        status_counts[row.status] = status_counts.get(row.status, 0) + 1
    adherence_rollup = AdherenceRollup(
        planned_count=planned_count,
        captured_count=captured,
        status_counts=status_counts,
    )

    green = amber = red = 0
    for d in days:
        verdict = (d.verdict or "").strip().lower()
        if verdict == "green":
            green += 1
        elif verdict == "amber":
            amber += 1
        elif verdict == "red":
            red += 1
    verdicts = VerdictRollup(green=green, amber=amber, red=red, total=green + amber + red)

    measured_peaks = [t.indoor_peak_c for t in thermal if t.indoor_peak_c is not None]
    avg_indoor_peak_c = _avg([t.indoor_peak_c for t in thermal])
    disruption_nights = sum(1 for peak in measured_peaks if peak >= thermal_disruption_c)
    nights_from_sleep_window = sum(1 for t in thermal if t.indoor_window_source == "sleep")
    nights_from_clock_fallback = sum(
        1 for t in thermal if t.indoor_window_source == "night_fallback"
    )
    thermal_window = provenance_window(
        kind=(
            "sleep"
            if nights_from_clock_fallback == 0
            else "mixed"
            if nights_from_sleep_window
            else "night_fallback"
        ),
        start=period_start,
        end=period_end,
        label=(
            f"{nights_from_sleep_window} night(s) measured over his real sleep window, "
            f"{nights_from_clock_fallback} over a clock fallback"
        ),
    )
    thermal_sources = {
        "table": "temperature_readings via night_indoor_peaks",
        "nightsInPeriod": len(thermal),
        "nightsWithAPeak": len(measured_peaks),
        "nightsFromSleepWindow": nights_from_sleep_window,
        "nightsFromClockFallback": nights_from_clock_fallback,
    }
    thermal_rollup = ThermalRollup(
        nights=len(thermal),
        avg_indoor_peak_c=avg_indoor_peak_c,
        avg_outdoor_overnight_low_c=_avg([t.outdoor_overnight_low_c for t in thermal]),
        disruption_nights=disruption_nights,
        nights_from_sleep_window=nights_from_sleep_window,
        nights_from_clock_fallback=nights_from_clock_fallback,
        provenance=provenance_packet(
            [
                Provenance(
                    figure=FIGURE_REVIEW_AVG_PEAK,
                    label="average bedroom peak this period",
                    value=avg_indoor_peak_c,
                    units="°C",
                    rule=(
                        "the mean of each night's highest reading; a night with no "
                        "readings is absent rather than counted as cold"
                    ),
                    window=thermal_window,
                    sources=thermal_sources,
                ),
                Provenance(
                    figure=FIGURE_REVIEW_DISRUPTION_NIGHTS,
                    label="nights the bedroom was warm enough to disrupt sleep",
                    value=disruption_nights,
                    units="nights",
                    rule=(
                        "a night counts when its peak reaches the threshold; nights "
                        "without a measured peak cannot count either way"
                    ),
                    window=thermal_window,
                    sources=thermal_sources,
                    threshold=provenance_threshold(
                        name="thermal disruption",
                        compared_against=thermal_disruption_c,
                        units="°C",
                        source="reviews.THERMAL_DISRUPTION_C",
                    ),
                ),
            ]
        ),
    )

    return ReviewRollup(
        period=period,
        period_start=period_start,
        period_end=period_end,
        day_count=(period_end - period_start).days + 1,
        sleep=sleep,
        recovery=recovery,
        training_load=load_rollup,
        adherence=adherence_rollup,
        verdicts=verdicts,
        thermal=thermal_rollup,
    )


def cautious_day_rollup(mornings: Iterable[Any]) -> CautiousDayRollup:
    """Amber and Red mornings, by what was off on them (Batches 296.6 and 413)."""

    reads = list(mornings)
    colours = [(row.verdict or "").strip().lower() for row in reads]
    return CautiousDayRollup(
        cautious_days=sum(colour in {"amber", "red"} for colour in colours),
        held_days=sum(
            colour == "green" and str(row.held).lower() == "true"
            for colour, row in zip(colours, reads, strict=True)
        ),
        by_cause=causes_by_morning(reads),
    )


# ---------------------------------------------------------------------------
# Claude review boundary (#47 pattern, reused for weekly + monthly)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClaudeReviewResult:
    output_markdown: str
    raw_response: dict[str, Any]
    model_name: str | None


class ReviewClient(Protocol):
    async def generate(
        self,
        *,
        context_packet: dict[str, Any],
        user_prompt: str,
    ) -> ClaudeReviewResult:
        """Generate the review narrative for an assembled rollup packet."""


class AnthropicReviewClient:
    """Thin HTTP boundary for Anthropic Messages (no SDK dependency, #47)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_name: str | None = None,
        max_tokens: int | None = None,
        system_prompt: str | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.anthropic_api_key
        self.model_name = model_name or settings.anthropic_model
        self.max_tokens = max_tokens or settings.anthropic_max_tokens
        self.thinking = configured_thinking()
        self.effort = configured_effort()
        # Batches 21/23 reuse this boundary with their own system prompt.
        self.system_prompt = system_prompt or SYSTEM_PROMPT

    async def generate(
        self,
        *,
        context_packet: dict[str, Any],
        user_prompt: str,
    ) -> ClaudeReviewResult:
        if not self.api_key:
            raise ReviewError("ANTHROPIC_API_KEY is not configured.")
        result = await generate_anthropic_text(
            api_key=self.api_key,
            model_name=self.model_name,
            max_tokens=self.max_tokens,
            thinking=self.thinking,
            effort=self.effort,
            system_prompt=self.system_prompt,
            user_prompt=user_prompt,
            error_cls=ReviewError,
        )
        return ClaudeReviewResult(
            output_markdown=result.output_markdown,
            raw_response=result.raw_response,
            model_name=result.model_name,
        )


def build_review_user_prompt(context_packet: Mapping[str, Any]) -> str:
    period = context_packet.get("period", "weekly")
    return (
        f"Write the {period} CheckMark review from this deterministic rollup packet.\n\n"
        "Lead with the required **Bottom line:** conclusion, then the four review sections.\n\n"
        "Rollup packet JSON:\n"
        f"{json.dumps(context_packet, ensure_ascii=True, sort_keys=True, default=str)}"
    )


def review_bottom_line(output_markdown: str) -> str:
    """Extract the review's proactive one-line conclusion.

    Current reviews are prompted to start with ``**Bottom line:**``. The bullet
    fallback keeps a stored review deliverable if the provider omits that label;
    it still uses review-authored substance and can never degrade to a generic
    "review ready" announcement.
    """
    lines = [line.strip() for line in output_markdown.splitlines() if line.strip()]
    for line in lines:
        normalized = line.replace("**", "")
        label, separator, value = normalized.partition(":")
        if separator and label.strip().casefold() == "bottom line" and value.strip():
            return value.strip()

    for line in lines:
        if line.startswith(("- ", "* ")) and line[2:].strip():
            return line[2:].strip()

    raise ReviewError("The weekly review did not include a usable conclusion.")


# ---------------------------------------------------------------------------
# Service result wrappers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReviewPreview:
    period: str
    period_start: date
    period_end: date
    rollup: ReviewRollup
    strength_brief: StrengthBriefResult
    ftp_drift: FtpDriftResult
    early_warning: EarlyWarningResult
    packet: dict[str, Any]
    latest_review: Analysis | None


@dataclass(frozen=True)
class ReviewRunResult:
    preview: ReviewPreview
    review: Analysis
    generated: bool


# ---------------------------------------------------------------------------
# DB service
# ---------------------------------------------------------------------------


class ReviewService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def preview(
        self,
        player: Profile,
        period: str,
        *,
        as_of: date | None = None,
    ) -> ReviewPreview:
        """Assemble the deterministic rollup packet. Never writes (#71)."""
        if period not in VALID_PERIODS:
            raise ValueError(f"Unknown review period: {period!r}")
        end_anchor = as_of or date.today()
        period_start, period_end = resolve_period_window(period, end_anchor)

        rollup = await self._build_rollup(player, period, period_start, period_end)
        strength = await StrengthBriefService(self.session).brief(player, as_of=period_end)
        insights = InsightsService(self.session)
        ftp_drift = await insights.ftp_drift(player, as_of=period_end)
        early_warning = await insights.early_warning(player, as_of=period_end)
        guardrails = await self._data_quality_guardrails(player.id)
        # Batch 347: what is on record as disturbing his numbers, from three weeks before
        # the period to the day the review speaks from (never a day still to come).
        recorded_disruptions = await load_recorded_disruptions(
            self.session,
            player.id,
            windows=await HolidayPauseService(self.session).get_windows(player),
            window_start=period_start - timedelta(days=REVIEW_LOOKBACK_DAYS),
            as_of=min(period_end, end_anchor),
        )
        baselines = await self._metric_baselines(player.id)
        training_schedule = await self._training_schedule(player.id)
        training_week = (
            await TrainingWeekService(self.session).build(player, as_of=end_anchor)
            if period == PERIOD_WEEKLY
            else None
        )
        week_ahead = (
            await WeekAheadService(self.session).build(
                player,
                week_start=period_end + timedelta(days=1),
            )
            if period == PERIOD_WEEKLY
            else None
        )
        # Batch 413: the plan's own key sessions as they stand on the day the review speaks
        # from, with how long he rode for each.
        rollup = replace(
            rollup,
            key_sessions=key_session_rollup(
                await self._planned_sessions(player.id, period_start, period_end),
                as_of=min(period_end, end_anchor),
                training_week=training_week,
            ),
        )

        packet = _build_packet(
            player=player,
            rollup=rollup,
            strength=strength,
            ftp_drift=ftp_drift,
            early_warning=early_warning,
            guardrails=guardrails,
            baselines=baselines,
            training_schedule=training_schedule,
            training_week_so_far=training_week,
            week_ahead=week_ahead,
            recorded_disruptions=recorded_disruptions,
        )
        # Batch 319: progress has a signal: fitness drift from fixed-power rides only, and
        # a "ready to progress" note that changes nothing.
        packet["progressSignal"] = await self._progress_signal(player.id, period_end)
        if period == PERIOD_WEEKLY:
            # Batch 320: what the week's cautious mornings advised, and the next morning.
            packet["tonightAdvice"] = review_summary(
                await self._tonight_advice_nights(player.id, period_start, period_end)
            )
            # Batch 407.8: a symptom that still held on his latest morning, which the week
            # ahead waits on.
            latest = await self._latest_symptoms(
                player.id, period_start, min(period_end, end_anchor)
            )
            packet["symptomHold"] = (
                symptom_hold(
                    latest[1], morning=latest[0], week_start=period_end + timedelta(days=1)
                )
                if latest is not None
                else None
            )
        latest_review = await self.latest_review(player.id, period, period_start)
        return ReviewPreview(
            period=period,
            period_start=period_start,
            period_end=period_end,
            rollup=rollup,
            strength_brief=strength,
            ftp_drift=ftp_drift,
            early_warning=early_warning,
            packet=packet,
            latest_review=latest_review,
        )

    async def run(
        self,
        player: Profile,
        period: str,
        *,
        as_of: date | None = None,
        client: ReviewClient | None = None,
        repair_call: RepairCall | None = None,
        force: bool = False,
        commit: bool = True,
    ) -> ReviewRunResult:
        """Generate the narrative and store it. Idempotent per period (#71)."""
        end_anchor = as_of or date.today()
        period_start, _ = resolve_period_window(period, end_anchor)
        # The external cron and in-process scheduler may overlap during cutover.
        # Serialize one user/period artifact before checking for an existing row,
        # so both paths cannot pay for and store the same review concurrently.
        #
        # Batch 232.1: non-blocking, for the same reason as
        # ``claim_generation_request`` — this lock is held across the paid call
        # below, so the loser would park a connection for the whole generation
        # and be cancelled at the 120s ``statement_timeout`` long before the
        # 300s read budget could return. This is the one path where the overlap
        # is designed rather than incidental (Decision #266 runs the Railway
        # ``weekly-review`` cron *and* the in-process scheduler on purpose), so
        # the loser has to exit cleanly rather than wait.
        acquired: bool | None = await self.session.scalar(
            select(
                func.pg_try_advisory_xact_lock(
                    _review_generation_lock_key(player.id, period, period_start)
                )
            )
        )
        if not acquired:
            raise GenerationRequestInProgress()
        preview = await self.preview(player, period, as_of=as_of)
        if (
            not force
            and preview.latest_review is not None
            and preview.latest_review.prompt_version == PROMPT_VERSION
        ):
            return ReviewRunResult(preview=preview, review=preview.latest_review, generated=False)

        alert_disagreements(
            preview.packet.get("crossSurfaceAgreement"),
            surface=f"{period}_review",
            user_id=player.id,
            subject=preview.period_start.isoformat(),
        )
        user_prompt = build_review_user_prompt(preview.packet)
        review_client = client or AnthropicReviewClient()
        async with workload_slot(workload="anthropic", user_id=player.id):
            generation = await review_client.generate(
                context_packet=preview.packet,
                user_prompt=user_prompt,
            )
        # Batch 369.2: one repair call if a statistics word slipped in (the production
        # client only, unless a test passes its own). Batch 413: a weekly review is read back
        # against its packet, and the same one call is asked to mend what it got wrong.
        repair = repair_call or (anthropic_repair_call if client is None else None)
        output_markdown = generation.output_markdown
        raw_response = dict(generation.raw_response)
        if repair is not None:
            output_markdown, repaired = await (
                repair_review(
                    preview.packet, output_markdown, call=repair, prompt_text=SYSTEM_PROMPT
                )
                if period == PERIOD_WEEKLY
                else repair_statistics_words(output_markdown, call=repair)
            )
            if repaired["attempted"]:
                raw_response["plainWordsRepair"] = repaired
        # Decision #541: last, so a name the repair put in is put right too.
        output_markdown, wrong_names = put_right_names(
            output_markdown, his_name=player.display_name, given=(SYSTEM_PROMPT, user_prompt)
        )
        if wrong_names:
            raw_response["wrongNames"] = wrong_names
        leaks = review_wording_leaks(output_markdown)
        if leaks:
            log.warning(
                "review_wording_leaks",
                user_id=str(player.id),
                period=period,
                period_start=preview.period_start.isoformat(),
                prompt_version=PROMPT_VERSION,
                leaks=list(leaks),
            )
        if period == PERIOD_WEEKLY:
            # What is left goes to Craig and is stored with the review; it is never held back.
            check, misses = read_back(preview.packet, output_markdown, prompt_text=SYSTEM_PROMPT)
            raw_response[REVIEW_CHECK_KEY] = check
            if misses:
                admin_alert(
                    log,
                    "weekly_review_check_missed",
                    kind=KIND_BRIEF_CHECK,
                    artifact="weekly_review",
                    user_id=str(player.id),
                    subject_date=preview.period_start.isoformat(),
                    prompt_version=PROMPT_VERSION,
                    misses=list(misses),
                )
        analysis = Analysis(
            user_id=player.id,
            activity_id=None,
            analysis_type=_ANALYSIS_TYPE_BY_PERIOD[period],
            subject_date=preview.period_start,
            generated_at_utc=_utcnow(),
            prompt_version=PROMPT_VERSION,
            model_name=generation.model_name,
            verdict=None,
            context_packet=preview.packet,
            output_markdown=output_markdown,
            raw_response=raw_response,
        )
        self.session.add(analysis)
        if commit:
            await self.session.commit()
            await self.session.refresh(analysis)
        else:
            await self.session.flush()
        return ReviewRunResult(preview=preview, review=analysis, generated=True)

    async def latest_review(
        self, user_id: uuid.UUID, period: str, period_start: date
    ) -> Analysis | None:
        return cast(
            Analysis | None,
            await self.session.scalar(
                select(Analysis)
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == _ANALYSIS_TYPE_BY_PERIOD[period],
                    Analysis.subject_date == period_start,
                )
                .order_by(desc(Analysis.generated_at_utc), desc(Analysis.created_at))
                .limit(1)
            ),
        )

    # -- rollup assembly ----------------------------------------------------

    async def _build_rollup(
        self,
        player: Profile,
        period: str,
        period_start: date,
        period_end: date,
    ) -> ReviewRollup:
        metrics = await self._daily_metrics(player.id, period_start, period_end)
        day_aggregates = await self._day_aggregates(player.id, period_start, period_end)
        sleeps = await self._sleeps(player.id, period_start, period_end)
        mornings = await self._morning_reads(
            player.id, period_start, period_end, timezone_name=player.timezone
        )
        verdicts = {day: row.verdict for day, row in mornings.items()}
        activities = await self._activities(player.id, period_start, period_end)
        adherence_rows = await self._adherence(player.id, period_start, period_end)
        planned_count = await self._planned_count(player.id, period_start, period_end)
        weather = await self._weather(player.id, period_start, period_end)
        temps, brief_temps = await self._temperature_peaks(
            player.id, period_start, period_end, player.timezone, sleeps
        )

        # Batch 205: a review describes the days as Mark was told them, so the
        # recovery readings are the wake rows; Body Battery charge below is a
        # finished local-day total and comes from the settled row instead.
        metric_by_date = index_morning_by_date(metrics)
        aggregate_by_date = index_day_aggregates_by_date(day_aggregates)
        sleep_by_date = {s.calendar_date: s for s in sleeps}
        all_days = sorted(set(metric_by_date) | set(sleep_by_date) | set(verdicts))
        profile_age, profile_sex = await self._profile_age_sex(player.id)
        days = [
            ReviewDay(
                day=day,
                sleep_score=sleep_by_date[day].score if day in sleep_by_date else None,
                age_adjusted_sleep_score=(
                    age_adjusted_sleep_score_for_row(
                        sleep_by_date[day], age=profile_age, sex=profile_sex
                    )
                    if day in sleep_by_date
                    else None
                ),
                sleep_duration_min=(
                    _minutes(sleep_by_date[day].duration_sec) if day in sleep_by_date else None
                ),
                deep_sleep_min=(
                    _minutes(sleep_by_date[day].deep_sleep_sec) if day in sleep_by_date else None
                ),
                rem_sleep_min=(
                    _minutes(sleep_by_date[day].rem_sleep_sec) if day in sleep_by_date else None
                ),
                hrv_ms=(
                    _as_float(metric_by_date[day].hrv_last_night_avg_ms)
                    if day in metric_by_date
                    else None
                ),
                readiness_score=(
                    metric_by_date[day].readiness_score if day in metric_by_date else None
                ),
                resting_hr_bpm=(
                    metric_by_date[day].resting_heart_rate_bpm if day in metric_by_date else None
                ),
                # Batch 205: the finished local-day total, not the wake row's
                # partial running figure (which the coverage gate blanks).
                body_battery_charged=(
                    complete_body_battery_charged(aggregate_by_date[day])
                    if day in aggregate_by_date
                    else None
                ),
                verdict=verdicts.get(day),
            )
            for day in all_days
        ]

        review_activities = [
            ReviewActivity(
                day=row.start_utc.date(),
                activity_type=row.activity_type or "unknown",
                duration_min=_minutes(row.duration_sec),
                training_load=(float(row.training_load) if row.training_load is not None else None),
            )
            for row in activities
        ]
        review_adherence = [
            ReviewAdherence(day=row.entry_date, status=row.adherence_status)
            for row in adherence_rows
        ]

        weather_low_by_date = {w.calendar_date: w.overnight_low_c for w in weather}
        thermal_nights = [
            ReviewThermalNight(
                day=day,
                indoor_peak_c=temps[day].peak_c if day in temps else None,
                outdoor_overnight_low_c=weather_low_by_date.get(day),
                indoor_window_source=temps[day].window_source if day in temps else None,
            )
            for day in sorted(set(temps) | set(weather_low_by_date))
        ]

        rollup = compute_review_rollup(
            days,
            review_activities,
            review_adherence,
            thermal_nights,
            period=period,
            period_start=period_start,
            period_end=period_end,
            planned_count=planned_count,
        )
        # Batch 272: the stated average bedroom peak against the brief's own peaks for
        # the same nights, derived from the readings already loaded above.
        bedroom = period_bedroom_check(
            figures=("rollup.thermal.avgIndoorPeakC", "rollup.thermal.disruptionNights"),
            scope=f"{period_start.isoformat()} to {period_end.isoformat()}",
            stated=rollup.thermal.avg_indoor_peak_c,
            shared_nights={day: peak.peak_c for day, peak in temps.items()},
            brief_nights=brief_temps,
        )
        return replace(
            rollup,
            cross_surface_agreement=evaluate_agreement([bedroom] if bedroom else []),
            cautious_days=cautious_day_rollup(mornings.values()),
            days=tuple(days),
            morning_reads=mornings,
        )

    async def _progress_signal(self, user_id: uuid.UUID, as_of: date) -> dict[str, Any]:
        """The progress signal from the last eight weeks of ride reads (Batch 319).

        Reads only the stored post-ride packets' ``intervals`` (projected) and each
        morning's colour; no new measurement.
        """

        start = as_of - timedelta(days=2 * PROGRESS_WINDOW_DAYS)
        intervals = Analysis.context_packet["intervals"]
        workout_type = Analysis.context_packet[("plannedWorkoutIr", "workoutType")].as_string()
        check_in = Analysis.context_packet["postRideCheckIn"]
        rows = (
            await self.session.execute(
                select(
                    Analysis.subject_date,
                    Analysis.activity_id,
                    intervals.label("intervals"),
                    workout_type.label("workout_type"),
                    check_in.label("check_in"),
                )
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == "post_workout",
                    Analysis.subject_date >= start,
                    Analysis.subject_date <= as_of,
                )
                .order_by(Analysis.activity_id, desc(Analysis.generated_at_utc))
            )
        ).all()
        latest: dict[Any, tuple[date, Any, str | None]] = {}
        # Batch 367.2: his effort for each day's ride, the harder if two (the cautious side).
        efforts: dict[date, float] = {}
        for row in rows:
            if row.activity_id in latest:
                continue
            latest[row.activity_id] = (row.subject_date, row.intervals, row.workout_type)
            effort = effort_from_check_in(row.check_in)
            if effort is not None:
                efforts[row.subject_date] = max(effort, efforts.get(row.subject_date, effort))
        rides = list(latest.values())
        mornings = await self._morning_reads(
            user_id, start, as_of + timedelta(days=1), timezone_name="UTC"
        )
        status = {day: getattr(row, "verdict", None) for day, row in mornings.items()}
        # Batch 367.1 (CI359-02): the note holds in a light week and near a test.
        hold = progress_hold(
            as_of=as_of,
            light_week=await self._light_week_near(user_id, as_of),
            last_test=last_ramp_test(rides),
            next_test=await self._next_test(user_id, as_of),
        )
        return progress_signal(
            rides_from_packets([(day, ride_intervals) for day, ride_intervals, _ in rides]),
            hard_sessions_from_packets(rides, status, efforts),
            as_of=as_of,
            hold=hold,
        )

    async def _light_week_near(self, user_id: uuid.UUID, as_of: date) -> bool:
        """Is the week reviewed, or the week ahead, a light week of his plan? (Batch 367.1)"""

        blocks = (
            await self.session.execute(
                select(PlanBlock.block_type).where(
                    PlanBlock.user_id == user_id,
                    PlanBlock.start_date <= as_of + timedelta(days=7),
                    PlanBlock.end_date >= as_of - timedelta(days=6),
                )
            )
        ).scalars()
        return any(
            any(kind in (block_type or "").lower() for kind in RECOVERY_CLASS_TYPES)
            for block_type in blocks
        )

    async def _next_test(self, user_id: uuid.UUID, as_of: date) -> date | None:
        """The next planned FTP test within four weeks, if any (Batch 367.1)."""

        planned = (
            await self.session.execute(
                select(PlannedWorkout)
                .where(
                    PlannedWorkout.user_id == user_id,
                    PlannedWorkout.is_active.is_(True),
                    PlannedWorkout.status != "skipped",
                    PlannedWorkout.workout_date > as_of,
                    PlannedWorkout.workout_date <= as_of + timedelta(days=PROGRESS_WINDOW_DAYS),
                )
                .order_by(PlannedWorkout.workout_date)
            )
        ).scalars()
        return next((row.workout_date for row in planned if is_test_workout(row)), None)

    async def _tonight_advice_nights(
        self, user_id: uuid.UUID, start: date, end: date
    ) -> list[AdviceNight]:
        """Each night in the period a morning advised something for (Batch 320).

        The advice is the latest stored morning's for its day; the answer is the next
        morning's check-in; the readings are that next morning's sleep score and overnight
        HRV (Batch 413: the readings themselves, not their change).
        """

        advice = Analysis.context_packet["tonightAdvice"]
        rows = (
            await self.session.execute(
                select(Analysis.subject_date, advice.label("advice"))
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == ANALYSIS_TYPE_MORNING,
                    Analysis.subject_date >= start - timedelta(days=1),
                    Analysis.subject_date < end,
                )
                .order_by(
                    Analysis.subject_date,
                    desc(Analysis.generated_at_utc),
                    desc(Analysis.created_at),
                )
            )
        ).all()
        given: dict[date, str] = {}
        for row in rows:
            if row.subject_date in given:
                continue
            stored = row.advice if isinstance(row.advice, Mapping) else None
            if stored is not None and isinstance(stored.get("key"), str):
                given[row.subject_date] = str(stored["key"])
            else:
                given.setdefault(row.subject_date, "")
        given = {day: key for day, key in given.items() if key}
        if not given:
            return []
        days = sorted({*given, *(day + timedelta(days=1) for day in given)})
        entries = (
            await self.session.execute(
                select(ManualEntry.entry_date, ManualEntry.tonight_advice_feedback_json).where(
                    ManualEntry.user_id == user_id,
                    ManualEntry.entry_date.in_(days),
                    ManualEntry.planned_workout_id.is_(None),
                    ManualEntry.activity_id.is_(None),
                )
            )
        ).all()
        answers: dict[date, str] = {}
        for entry_date, feedback in entries:
            if isinstance(feedback, Mapping) and isinstance(feedback.get("answer"), str):
                answers[entry_date - timedelta(days=1)] = str(feedback["answer"])
        sleeps = {row.calendar_date: row for row in await self._sleeps(user_id, days[0], days[-1])}
        metrics = index_morning_by_date(await self._daily_metrics(user_id, days[0], days[-1]))

        def _next(rows: Mapping[date, Any], day: date, name: str) -> float | None:
            return _as_float(getattr(rows.get(day + timedelta(days=1)), name, None))

        return [
            AdviceNight(
                given_on=day,
                key=key,
                answer=answers.get(day),
                next_sleep_score=_next(sleeps, day, "score"),
                next_hrv_ms=_next(metrics, day, "hrv_last_night_avg_ms"),
            )
            for day, key in sorted(given.items())
        ]

    async def _daily_metrics(self, user_id: uuid.UUID, start: date, end: date) -> list[DailyMetric]:
        """Every observation in the window; the caller splits them by phase.

        Batch 280: the recovery readings are typed columns, so Garmin's ~40 KB
        daily document stays in the database. Body Battery charge, which needs
        the document's coverage facts, comes from :meth:`_day_aggregates`.
        """
        rows = (
            (
                await self.session.execute(
                    select(DailyMetric)
                    .options(without_daily_metric_raw_payload())
                    .where(
                        DailyMetric.user_id == user_id,
                        DailyMetric.calendar_date >= start,
                        DailyMetric.calendar_date <= end,
                    )
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _day_aggregates(
        self, user_id: uuid.UUID, start: date, end: date
    ) -> list[DayAggregates]:
        """The window's running local-day totals with their coverage, projected (Batch 280)."""
        rows = (
            await self.session.execute(
                select_day_aggregates().where(
                    DailyMetric.user_id == user_id,
                    DailyMetric.calendar_date >= start,
                    DailyMetric.calendar_date <= end,
                )
            )
        ).all()
        return [DayAggregates.from_row(row) for row in rows]

    async def _sleeps(self, user_id: uuid.UUID, start: date, end: date) -> list[Sleep]:
        rows = (
            (
                await self.session.execute(
                    select(Sleep)
                    .options(without_sleep_raw_payload())
                    .where(
                        Sleep.user_id == user_id,
                        Sleep.calendar_date >= start,
                        Sleep.calendar_date <= end,
                    )
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _morning_reads(
        self, user_id: uuid.UUID, start: date, end: date, *, timezone_name: str
    ) -> dict[date, Any]:
        """The morning read Mark was given each day, projected (Batch 296).

        The colour and, for a graded morning, its engine, held flag, floor and domain
        ratings: a few hundred bytes a row rather than the whole packet.
        """
        packet = Analysis.context_packet
        rows = (
            await self.session.execute(
                select(
                    Analysis.subject_date,
                    Analysis.generated_at_utc,
                    Analysis.created_at,
                    Analysis.verdict,
                    packet[("verdict", "engine")].as_string().label("engine"),
                    packet[("verdict", "held")].as_string().label("held"),
                    packet[("verdict", "graded", "floor")].as_string().label("floor"),
                    packet[("verdict", "graded", "domains")].label("domains"),
                )
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == ANALYSIS_TYPE_MORNING,
                    Analysis.subject_date >= start,
                    Analysis.subject_date <= end,
                )
                .order_by(Analysis.generated_at_utc.asc())
            )
        ).all()
        # Batch 205: the freshest row no longer wins. A review recounts the
        # colours Mark was given that period, so an evening regeneration cannot
        # change what the period is reported to have contained.
        return delivered_rows(rows, timezone_name=timezone_name)

    async def _latest_symptoms(
        self, user_id: uuid.UUID, start: date, end: date
    ) -> tuple[date, Any] | None:
        """``(morning, its symptoms record)`` for his latest morning in the window (Batch 407.8).

        The freshest run of that morning wins: a later check-in can set or clear a floor.
        """
        packet = Analysis.context_packet
        row = (
            await self.session.execute(
                select(
                    Analysis.subject_date,
                    packet[("verdict", "acutePhysiology", "symptoms")].label("symptoms"),
                )
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == ANALYSIS_TYPE_MORNING,
                    Analysis.subject_date >= start,
                    Analysis.subject_date <= end,
                )
                .order_by(Analysis.subject_date.desc(), Analysis.generated_at_utc.desc())
                .limit(1)
            )
        ).first()
        return (row.subject_date, row.symptoms) if row is not None else None

    async def _planned_sessions(
        self, user_id: uuid.UUID, start: date, end: date
    ) -> list[PlannedWorkout]:
        return list(
            (
                await self.session.execute(
                    select(PlannedWorkout).where(
                        PlannedWorkout.user_id == user_id,
                        PlannedWorkout.is_active.is_(True),
                        PlannedWorkout.workout_date >= start,
                        PlannedWorkout.workout_date <= end,
                    )
                )
            )
            .scalars()
            .all()
        )

    async def _activities(self, user_id: uuid.UUID, start: date, end: date) -> list[Activity]:
        start_dt = datetime(start.year, start.month, start.day)
        end_dt = datetime(end.year, end.month, end.day) + timedelta(days=1)
        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(
                        Activity.user_id == user_id,
                        Activity.start_utc >= start_dt,
                        Activity.start_utc < end_dt,
                    )
                )
            )
            .scalars()
            .all()
        )
        return [row for row in rows if start <= row.start_utc.date() <= end]

    async def _adherence(self, user_id: uuid.UUID, start: date, end: date) -> list[ManualEntry]:
        rows = (
            (
                await self.session.execute(
                    select(ManualEntry).where(
                        ManualEntry.user_id == user_id,
                        ManualEntry.planned_workout_id.is_not(None),
                        ManualEntry.entry_date >= start,
                        ManualEntry.entry_date <= end,
                    )
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _planned_count(self, user_id: uuid.UUID, start: date, end: date) -> int:
        rows = (
            (
                await self.session.execute(
                    select(PlannedWorkout.workout_date).where(
                        PlannedWorkout.user_id == user_id,
                        PlannedWorkout.is_active.is_(True),
                        PlannedWorkout.workout_date >= start,
                        PlannedWorkout.workout_date <= end,
                    )
                )
            )
            .scalars()
            .all()
        )
        return len(set(rows))

    async def _weather(self, user_id: uuid.UUID, start: date, end: date) -> list[WeatherDaily]:
        rows = (
            (
                await self.session.execute(
                    select(WeatherDaily).where(
                        WeatherDaily.user_id == user_id,
                        WeatherDaily.calendar_date >= start,
                        WeatherDaily.calendar_date <= end,
                    )
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _temperature_peaks(
        self,
        user_id: uuid.UUID,
        start: date,
        end: date,
        timezone_name: str,
        sleeps: Sequence[Sleep],
    ) -> tuple[dict[date, NightIndoorPeak], dict[date, float]]:
        """Peak indoor temperature per local night, keyed by the wake date.

        Batch 268: this used to attribute every reading before 18:00 local to
        that day and everything after to the next, with no sleep-window filter at
        all — so an afternoon in an empty house was reported to Mark as his
        bedroom. The windowing now lives in ``night_thermal`` and is shared with
        ``TrendService._indoor_peaks``, which carried a byte-for-byte copy of the
        same defect.

        Batch 272: the second map is the brief's own peak for each night, from the
        same rows, so the cross-surface check needs no query of its own.
        """
        # Cover the overnight windows feeding each in-range wake date. The
        # earliest a night can start is 21:30 local on ``start - 1``, and the
        # latest it can end is 09:00 local on ``end``, so these bounds are
        # already wide enough and need no change.
        win_start = datetime.combine(start - timedelta(days=1), datetime.min.time())
        win_end = datetime.combine(end, datetime.max.time())
        rows = (
            (
                await self.session.execute(
                    select(TemperatureReading)
                    .options(temperature_series_columns())
                    .where(
                        TemperatureReading.user_id == user_id,
                        TemperatureReading.captured_at_utc >= win_start,
                        TemperatureReading.captured_at_utc <= win_end,
                    )
                )
            )
            .scalars()
            .all()
        )
        return (
            night_indoor_peaks(
                list(rows), sleeps, start=start, end=end, timezone_name=timezone_name
            ),
            brief_night_peaks(
                list(rows), sleeps, start=start, end=end, timezone_name=timezone_name
            ),
        )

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

    async def _training_schedule(self, user_id: uuid.UUID) -> dict[str, Any]:
        rows = (
            (
                await self.session.execute(
                    select(KnowledgeBase)
                    .where(
                        KnowledgeBase.user_id == user_id,
                        KnowledgeBase.section.in_(["training_schedule", "training_plan"]),
                        KnowledgeBase.is_active.is_(True),
                    )
                    .order_by(KnowledgeBase.section.asc())
                )
            )
            .scalars()
            .all()
        )
        return serialize_training_schedule({row.section: row.content for row in rows})

    async def _data_quality_guardrails(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        section = await self.session.scalar(
            select(KnowledgeBase).where(
                KnowledgeBase.user_id == user_id,
                KnowledgeBase.section == "data_quality_rules",
                KnowledgeBase.is_active.is_(True),
            )
        )
        if section and isinstance(section.content, dict):
            rules = section.content.get("rules")
            if isinstance(rules, list):
                return [
                    rule
                    for rule in rules
                    if isinstance(rule, dict) and rule.get("id") not in _GUARDRAILS_NOT_SENT
                ]
        return []

    async def _profile_age_sex(self, user_id: uuid.UUID) -> tuple[int | None, str | None]:
        row = await self.session.scalar(
            select(KnowledgeBase).where(
                KnowledgeBase.user_id == user_id,
                KnowledgeBase.section == "profile",
                KnowledgeBase.is_active.is_(True),
            )
        )
        content = row.content if row and isinstance(row.content, dict) else {}
        raw_age = content.get("age")
        raw_sex = content.get("sex")
        age = int(raw_age) if isinstance(raw_age, int | float) else None
        sex = raw_sex if isinstance(raw_sex, str) else None
        return age, sex


# ---------------------------------------------------------------------------
# Packet serialization
# ---------------------------------------------------------------------------


#: Batch 413: this rule is about a column of an old spreadsheet, which no review reads. Sent
#: with every packet, it was told back to Mark ("ignoring the broken duration figure") and
#: could only put him off the sleep durations Garmin records.
_GUARDRAILS_NOT_SENT: Final = frozenset({"ignore_excel_duration"})

#: Batch 407.8: what a symptom leaves holding on a morning with no floor of its own. A
#: very high blood pressure is that morning's reading alone, so the week does not wait on it.
HOLD_FLOOR: Final = "floor"
HOLD_FOLLOW_UP: Final = "follow_up"
_HOLD_EASING_KINDS: Final = frozenset(
    {EASING_FEVER_FOLLOW_UP, EASING_FEVER_RETURN, EASING_CHEST_FOLLOW_UP, EASING_CHEST_QUESTION}
)


def symptom_hold(symptoms: Any, *, morning: date, week_start: date) -> dict[str, Any] | None:
    """A symptom that still held on his latest morning, which the week ahead waits on, or
    ``None`` (Batch 407.8). The app's own words come with it; nothing of his own."""

    if not isinstance(symptoms, Mapping):
        return None
    open_follow_ups = [
        name
        for name, key in (("fever", "feverFollowUp"), ("chest", "chestFollowUp"))
        if isinstance(symptoms.get(key), Mapping) and symptoms[key].get("open") is True
    ]
    hold: dict[str, Any] = {"morning": morning.isoformat(), "openFollowUps": open_follow_ups}
    raw_easing = symptoms.get("easing")
    easing: Mapping[str, Any] = raw_easing if isinstance(raw_easing, Mapping) else {}
    if symptoms.get("triggered") is True:
        reason = symptoms.get("reason")
        return {
            **hold,
            "kind": HOLD_FLOOR,
            "label": symptoms.get("label"),
            "reason": plain_floor_reason(reason) if isinstance(reason, str) else None,
            "planLine": symptoms.get("planLine"),
        }
    if easing.get("kind") in _HOLD_EASING_KINDS:
        hold.update(
            kind=easing["kind"],
            reason=easing.get("reason"),
            planLine=easing.get("planLine"),
            reportedOn=easing.get("reportedOn"),
        )
        if easing["kind"] == EASING_FEVER_RETURN:
            day, of = easing.get("day"), easing.get("of")
            if not isinstance(day, int) or not isinstance(of, int):
                return None
            easy_until = morning + timedelta(days=max(of - day, 0))
            if easy_until < week_start:
                return None
            hold["easyUntil"] = easy_until.isoformat()
            hold["easyUntilDay"] = day_words(easy_until)
        return hold
    if open_follow_ups:
        return {**hold, "kind": HOLD_FOLLOW_UP, "reason": None, "planLine": None}
    return None


def _build_packet(
    *,
    player: Profile,
    rollup: ReviewRollup,
    strength: StrengthBriefResult,
    ftp_drift: FtpDriftResult,
    early_warning: EarlyWarningResult,
    guardrails: list[dict[str, Any]],
    baselines: Sequence[MetricBaseline] = (),
    training_schedule: Mapping[str, Any] | None = None,
    training_week_so_far: Mapping[str, Any] | None = None,
    week_ahead: Mapping[str, Any] | None = None,
    recorded_disruptions: RecordedDisruptions | None = None,
) -> dict[str, Any]:
    weekly = rollup.period == PERIOD_WEEKLY
    bands = baseline_band_packet(
        baselines,
        keys={
            "readiness_score",
            "hrv_7_day_avg_ms",
            "resting_heart_rate_bpm",
            "age_adjusted_sleep_score",
            "sleep_score",
        },
    )
    return {
        "packetType": "deep_review",
        "packetVersion": PACKET_VERSION,
        "period": rollup.period,
        "periodStart": rollup.period_start.isoformat(),
        "periodEnd": rollup.period_end.isoformat(),
        "dayCount": rollup.day_count,
        "generatedAtUtc": _utcnow().isoformat() + "Z",
        "profile": {
            "userId": str(player.id),
            "displayName": player.display_name,
            "timezone": player.timezone,
        },
        "rollup": _model_rollup(rollup),
        # Batch 413: the week itself, morning by morning, with each measure across them.
        "weekByMorning": (
            week_by_morning(rollup.days, rollup.morning_reads, bands) if weekly else None
        ),
        # Batch 272: every figure checked against its other derivation, and which
        # ones failed. The prompt treats a failed figure as unreliable.
        "crossSurfaceAgreement": rollup.cross_surface_agreement,
        "personalBaselines": bands,
        "trainingSchedule": dict(training_schedule or {}),
        "trainingWeekSoFar": (
            dict(training_week_so_far) if training_week_so_far is not None else None
        ),
        "weekAhead": dict(week_ahead) if week_ahead is not None else None,
        # Batch 347: holidays, nights away, illness and drink on record, read by
        # KNOWN_DISRUPTION_RULE. Only a caller that never loaded it leaves it out.
        "recordedDisruptions": (
            recorded_disruptions.to_packet() if recorded_disruptions is not None else None
        ),
        "strengthBrief": (
            strength_packet(strength, training_week=training_week_so_far, week_ahead=week_ahead)
            if weekly
            else strength_packet(strength)
        ),
        "insights": {
            # Batch 319: no FTP is proposed here any more. Watts per heartbeat across every
            # ride moved with the session mix (295 W on 29 Jun, 272 W on 31 Aug); his
            # fitness is read from fixed-power rides only (progressSignal), and his FTP is
            # set by the ramp test.
            "earlyWarning": early_warning_packet(early_warning),
        },
        "dataQualityGuardrails": guardrails,
        "prompt": {
            "version": PROMPT_VERSION,
            "systemHash": prompt_system_hash(SYSTEM_PROMPT),
            "outputRules": [
                "four_sections_trends_wins_worth_watching_recommendations",
                "ground_every_claim_in_packet_numbers",
                "give_recorded_disruption_first_as_likely_cause",
                "plain_words_no_statistics_jargon_or_field_names",
                "interpret_recovery_against_personal_baselines",
                "treat_training_schedule_as_nominal_only",
                "ground_week_history_in_training_week_so_far",
                "fold_week_ahead_guidance_into_weekly_review",
                "week_ahead_is_explanatory_only",
                "recovery_week_targets_zero_are_not_shortfalls",
                "surface_long_build_run_position_and_missing_recovery_reason",
                "never_reference_left_right_power_balance",
                "exclude_wrist_hr_strength_from_recovery",
                "say_how_the_week_moved_from_its_own_mornings",
                "explain_a_cautious_morning_by_what_was_off",
                "say_when_a_figure_rests_on_few_mornings",
            ],
        },
    }


def _model_rollup(rollup: ReviewRollup) -> dict[str, Any]:
    """The rollup as the review is sent it.

    The Reviews screen shows how the two halves of the period compared. A weekly review is
    not sent that comparison (Batch 413): three mornings against four was told to Mark as a
    slide through the week, and ``weekByMorning`` has the mornings themselves.
    """

    packet = rollup_packet(rollup)
    if rollup.period != PERIOD_WEEKLY:
        return packet
    for name in ("sleep", "recovery"):
        packet[name] = {
            key: value
            for key, value in packet[name].items()
            if key not in {"trend", "trendEvidence"}
        }
    return packet


def rollup_packet(rollup: ReviewRollup) -> dict[str, Any]:
    weekly = rollup.period == PERIOD_WEEKLY
    return {
        "coverage": {
            "expectedDays": rollup.day_count,
            "sleepNights": rollup.sleep.nights,
            "sleepMissingDays": max(rollup.day_count - rollup.sleep.nights, 0),
            "recoveryDays": rollup.recovery.days,
            "recoveryMissingDays": max(rollup.day_count - rollup.recovery.days, 0),
            "morningVerdictDays": rollup.verdicts.total,
            "morningVerdictMissingDays": max(rollup.day_count - rollup.verdicts.total, 0),
            "thermalNights": rollup.thermal.nights,
            "thermalMissingDays": max(rollup.day_count - rollup.thermal.nights, 0),
            "activityCount": rollup.training_load.activity_count,
            "plannedCount": rollup.adherence.planned_count,
            "adherenceCapturedCount": rollup.adherence.captured_count,
            "coverageStatus": _coverage_status(
                present=min(rollup.sleep.nights, rollup.recovery.days),
                expected=rollup.day_count,
            ),
        },
        "sleep": {
            "nights": rollup.sleep.nights,
            "avgScore": rollup.sleep.avg_score,
            "avgAgeAdjustedScore": rollup.sleep.avg_age_adjusted_score,
            "avgDurationMin": rollup.sleep.avg_duration_min,
            "avgDeepMin": rollup.sleep.avg_deep_min,
            "avgRemMin": rollup.sleep.avg_rem_min,
            "trend": rollup.sleep.trend,
            "trendEvidence": _trend_evidence_packet(rollup.sleep.trend_evidence),
        },
        "recovery": {
            "days": rollup.recovery.days,
            "avgHrvMs": rollup.recovery.avg_hrv_ms,
            "avgReadiness": rollup.recovery.avg_readiness,
            "avgRestingHrBpm": rollup.recovery.avg_resting_hr_bpm,
            "avgBodyBatteryCharged": rollup.recovery.avg_body_battery_charged,
            "trend": rollup.recovery.trend,
            "trendEvidence": _trend_evidence_packet(rollup.recovery.trend_evidence),
        },
        "trainingLoad": {
            "activityCount": rollup.training_load.activity_count,
            "totalLoad": rollup.training_load.total_load,
            "totalDurationMin": rollup.training_load.total_duration_min,
            "byType": rollup.training_load.by_type,
        },
        "adherence": {
            "plannedCount": rollup.adherence.planned_count,
            "capturedCount": rollup.adherence.captured_count,
            "statusCounts": rollup.adherence.status_counts,
            "sourceState": (
                "planned_workouts_present"
                if rollup.adherence.planned_count > 0
                else "no_active_plan_rows"
            ),
            "zeroInterpretation": (
                "No active planned-workout rows were present in this period; do not "
                "describe this as zero planned training."
                if rollup.adherence.planned_count == 0
                else None
            ),
        },
        "verdicts": {
            "green": rollup.verdicts.green,
            "amber": rollup.verdicts.amber,
            "red": rollup.verdicts.red,
            "total": rollup.verdicts.total,
        },
        # Batch 296.6: whether caution is costing him training.
        "keySessions": (
            key_session_packet(rollup.key_sessions, each=weekly)
            if rollup.key_sessions is not None
            else None
        ),
        "cautiousDays": (
            {
                "total": rollup.cautious_days.cautious_days,
                "heldDays": rollup.cautious_days.held_days,
                "byCause": rollup.cautious_days.by_cause,
                "meaning": (
                    "total is the mornings that were some fatigue or still recovering. "
                    "byCause is on how many of them each thing was off, so one morning can "
                    "count under two. heldDays were recovered mornings with the day's "
                    "targets held."
                ),
            }
            if rollup.cautious_days is not None
            else None
        ),
        "thermal": {
            "nights": rollup.thermal.nights,
            "avgIndoorPeakC": rollup.thermal.avg_indoor_peak_c,
            # Batch 268: was ``avgOvernightLowC``, which the 20 Sep review
            # narrated as Mark's bedroom. It is the weather station's figure and
            # the key now says so, because a packet field name is not a word for
            # Mark (Batch 230's follow-up is the precedent).
            "avgOutdoorOvernightLowC": rollup.thermal.avg_outdoor_overnight_low_c,
            "disruptionNights": rollup.thermal.disruption_nights,
            # Batch 273.2: the working behind the two thermal figures, so the review
            # screen's "How these numbers were worked out" panel can show it. Built
            # by Batch 273 and never serialised, so neither the panel nor the model
            # could see it.
            "provenance": rollup.thermal.provenance,
            "indoorPeakSource": {
                "sleepWindowNights": rollup.thermal.nights_from_sleep_window,
                "clockFallbackNights": rollup.thermal.nights_from_clock_fallback,
                "meaning": (
                    "Indoor peaks are measured over the hours Mark was recorded asleep. "
                    "Where no sleep row existed the 21:30-09:00 clock window was used "
                    "instead, and those nights are counted separately. "
                    "avgOutdoorOvernightLowC is the outdoor weather low, not the bedroom."
                ),
            },
        },
    }


def _trend_evidence_packet(evidence: TrendEvidence) -> dict[str, Any]:
    return {
        "metricKey": evidence.metric_key,
        "firstHalfMean": evidence.first_half_mean,
        "secondHalfMean": evidence.second_half_mean,
        "delta": evidence.delta,
        "firstHalfCount": evidence.first_half_count,
        "secondHalfCount": evidence.second_half_count,
        "minAbsoluteDelta": evidence.min_absolute_delta,
        "trend": evidence.trend,
    }


def _coverage_status(*, present: int, expected: int) -> str:
    if expected <= 0 or present <= 0:
        return "no_data"
    ratio = present / expected
    if ratio >= 0.8:
        return "good"
    if ratio >= 0.5:
        return "partial"
    return "sparse"


def _as_float(value: float | int | None) -> float | None:
    return float(value) if value is not None else None


def _minutes(seconds: int | float | None) -> int | None:
    return round(seconds / 60) if seconds is not None else None

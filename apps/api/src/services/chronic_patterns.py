"""Deterministic chronic sleep-pattern suggestions and structural action signal.

Batch 59 turns the age-norm and personal-baseline reads into small, grounded
actions when a pattern repeats across weeks. Batch 171 keeps those advisory cards
unchanged and derives a deterministic deload-proposal signal from a protected
recovery-marker pattern. Batch 182 qualifies clustered Red mornings by cause and
limits that acute path to a week-preserving rearrangement. This module still does
not mutate the plan or set the daily verdict; the executable-coaching and
restructure services own action behind the existing approval rails.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import (
    Analysis,
    CheckInReading,
    DailyMetric,
    KnowledgeBase,
    ManualEntry,
    MetricBaseline,
    PlanBlock,
    PlannedWorkout,
    Sleep,
)
from src.models.profile import Profile
from src.services.age_norms import build_age_comparison, rem_sleep_pct_for_row
from src.services.away_nights import (
    AWAY_REASONS,
    HOLIDAY_WINDOWS_SECTION,
    current_readings,
    holiday_wake_dates,
    recorded_away_wake_dates,
    reported_now_or_last_night,
    stored_holiday_windows,
)
from src.services.bulk_history_reads import (
    without_daily_metric_raw_payload,
    without_sleep_raw_payload,
)
from src.services.daily_metric_phase import prefer_morning
from src.services.delivered_verdict import delivered_verdicts
from src.services.driver_levers import describe_evidence, select_lever
from src.services.hrv_recalibration import detect_hrv_recalibration, is_band_artifact
from src.services.insights import DriverCorrelation
from src.services.notes_reader import NotesReaderService
from src.services.personal_baselines import whole_range
from src.services.rem_interventions import RemRotation, select_rem_interventions
from src.services.sleep_scoring import age_adjusted_sleep_score_for_row
from src.services.standing_habits import complied_intervention_ids
from src.services.symptom_check import ILLNESS_SYMPTOM_ANSWERS, SYMPTOM_LABELS

WINDOW_DAYS = 28
MIN_OBSERVED_NIGHTS = 21
MIN_METRIC_SAMPLES = 10
CHRONIC_ACTION_MISS_RATIO = 0.7
CHRONIC_ACTION_RED_WINDOW_DAYS = 7
CHRONIC_ACTION_RED_THRESHOLD = 2
CHRONIC_DELOAD_WINDOW_DAYS = 7
RECOVERY_DEBT_EXPLAINED_MIN = 24 * 60
ACUTE_RED_EXCLUSION_LIMIT = 1
ACUTE_RED_EXCLUSION_MAX_AGE_DAYS = 2
TRAINING_DEBT_EXCLUSION_LIMIT = 1
TRAINING_DEBT_EXCLUSION_MAX_AGE_DAYS = 2
RED_MORNING_EXCLUSION_LIMIT = min(ACUTE_RED_EXCLUSION_LIMIT, TRAINING_DEBT_EXCLUSION_LIMIT)

# Batch 270: a band artifact draws on its own budget, never on the shared one
# above (Craig, 2026-09-22). The existing caps bound Reds where the strain was
# real and only its *cause* was explained, so an excuse cannot make a cluster
# vanish. A band artifact is a different thing: the strain was never there,
# because the measurement moved and the man did not, and the two should not
# compete for one allowance. The cap is 3 rather than unbounded because the
# observed Garmin excursion lasted two days and a seven-day window in which
# four or more Reds are all mis-measured is far likelier to be a fault in the
# detector than a vendor event — that should surface as a cluster, not be
# silently absorbed.
BAND_ARTIFACT_EXCLUSION_LIMIT = 3
# Garmin's acute-load reading is independent of its recovery clock. Requiring a
# positive value means the clock alone can never make a Red disappear from the
# cluster; the cap and age bounds below keep even corroborated debt finite.
TRAINING_DEBT_CORROBORATING_ACUTE_LOAD_MIN = 1.0

_PLANNED_RECOVERY_BLOCK_TYPES = frozenset({"recovery", "taper", "consolidation"})
_HEALTHY_HRV_STATES = frozenset({"balanced", "stable", "optimal", "normal"})

_ACUTE_EXOGENOUS_CHECK_IN_CAUSES = frozenset({"alcohol", "illness", "travel"})
_ENDOGENOUS_TRAINING_CHECK_IN_CAUSES = frozenset({"deliberate_rest", "training_load"})

# Batch 297: the causes come from the notes reader (``services.notes_reader``), not
# regular expressions. Batch 212 showed why patterns could not do the job: a bare
# "cold" about his bedroom tagged illness on two mornings, and an acute tag can
# excuse a Red morning from the chronic cluster (``_qualify_red_morning``). Batch
# 194's bounds are unchanged: only acute alcohol, illness or travel may excuse a Red,
# only when HRV and resting HR do not contradict it, only the newest, for two days.
# With no reading, no cause is found and the Red counts.
CHECK_IN_CAUSE_ORDER: tuple[str, ...] = (
    "alcohol",
    "illness",
    "travel",
    "deliberate_rest",
    "training_load",
)
#: The reader's symptom flags that count as the ``illness`` cause. A chest-or-heart
#: symptom is not an illness excuse (Batch 294).
_ILLNESS_FLAGS: tuple[str, ...] = ("fever_aches", "head_cold", "unwell")


def reading_causes(reading: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """``(cause, his words)`` from one stored reading, in the cause order. Pure.

    Acute causes count only for now or last night; the endogenous ones (a recovery
    week, training load) count unless the note places them before last night.
    """

    def flag(name: str) -> Mapping[str, Any]:
        value = reading.get(name)
        return value if isinstance(value, Mapping) else {}

    found: dict[str, str] = {}
    for name in ("alcohol", "travel"):
        item = flag(name)
        # Decision #429: one rule for "the night just gone", shared with the away nights.
        if reported_now_or_last_night(item):
            found[name] = str(item.get("words") or "")
    for name in _ILLNESS_FLAGS:
        item = flag(name)
        if (
            item.get("state") == "present"
            and item.get("who") == "him"
            and item.get("when") in {"now", "last_night"}
            and "illness" not in found
        ):
            found["illness"] = str(item.get("words") or "")
    for name in ("deliberate_rest", "training_load"):
        item = flag(name)
        if item.get("state") == "present" and item.get("when") != "earlier":
            found[name] = str(item.get("words") or "")
    return tuple((cause, found[cause]) for cause in CHECK_IN_CAUSE_ORDER if cause in found)


_RECOVERY_ACTION_METRICS = frozenset(
    {"readiness_score", "hrv_7_day_avg_ms", "resting_heart_rate_bpm"}
)

# Decision #429: how many nights one reading of a metric averages. Garmin's 7-day HRV
# on a wake date is that night and the six before it, so a night away stays inside it
# for a week after he is home, and low mornings at home after a holiday can be the
# holiday's nights still in the average. Every other metric is one night's own reading.
_NIGHTS_PER_READING: dict[str, int] = {"hrv_7_day_avg_ms": 7}
MAX_NIGHTS_PER_READING = max(_NIGHTS_PER_READING.values())


def nights_per_reading(metric_key: str) -> int:
    return _NIGHTS_PER_READING.get(metric_key, 1)


def _includes_away_night(day: date, *, span: int, away_nights: frozenset[date]) -> bool:
    """True when any night a reading on ``day`` averages is a recorded night away."""

    return any(day - timedelta(days=offset) in away_nights for offset in range(span))


# One measured sample of a flag: missed, value, label, reference, better direction, and
# whether its reading includes a recorded night away (Decision #429).
_Sample = tuple[bool, float | None, str, str, Literal["higher", "lower"], bool]

SuggestionTone = Literal["watch", "protect"]
SuggestionStatus = Literal["insufficient_history", "clear", "active"]


@dataclass(frozen=True)
class SleepNight:
    calendar_date: date
    score: int | None = None
    age_adjusted_score: int | None = None
    duration_sec: int | None = None
    deep_sleep_sec: int | None = None
    light_sleep_sec: int | None = None
    rem_sleep_sec: int | None = None
    awake_sleep_sec: int | None = None
    restless_moments_count: int | None = None
    resting_heart_rate_bpm: int | None = None


@dataclass(frozen=True)
class RecoveryDay:
    calendar_date: date
    readiness_score: int | None = None
    hrv_7_day_avg_ms: int | None = None
    resting_heart_rate_bpm: int | None = None
    recovery_time_min: int | None = None
    acute_load: float | None = None
    hrv_last_night_avg_ms: int | None = None
    hrv_status: str | None = None
    hrv_baseline_low_ms: int | None = None
    hrv_baseline_high_ms: int | None = None


@dataclass(frozen=True)
class BaselineBand:
    metric_key: str
    label: str
    lower_quartile: float | None
    upper_quartile: float | None
    median: float | None
    mean: float | None
    sample_count: int


@dataclass(frozen=True)
class PatternFlag:
    metric_key: str
    label: str
    source: Literal["age_norm", "personal_baseline"]
    samples: int
    misses: int
    miss_ratio: float
    comparator: str
    latest_value: float | None
    better: Literal["higher", "lower"]
    # Decision #429: the samples, and the misses, whose reading includes a night he is
    # on record as spending away. Counted, never excluded: the flag, its tone and the
    # deload signal still see every sample, so no caution is removed.
    away_samples: int = 0
    away_misses: int = 0
    nights_per_reading: int = 1

    @property
    def home_samples(self) -> int:
        return self.samples - self.away_samples

    @property
    def home_misses(self) -> int:
        return self.misses - self.away_misses

    @property
    def mostly_away(self) -> bool:
        """More than half the misses include a recorded night away."""

        return self.away_misses * 2 > self.misses


@dataclass(frozen=True)
class AwaySplit:
    """How a flag's count divides between nights away and nights at home (#429)."""

    nights_per_reading: int
    samples: int
    misses: int
    home_samples: int
    home_misses: int
    mostly_away: bool

    @classmethod
    def from_flag(cls, flag: PatternFlag) -> AwaySplit | None:
        if flag.away_samples == 0:
            return None
        return cls(
            nights_per_reading=flag.nights_per_reading,
            samples=flag.away_samples,
            misses=flag.away_misses,
            home_samples=flag.home_samples,
            home_misses=flag.home_misses,
            mostly_away=flag.mostly_away,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "nightsPerReading": self.nights_per_reading,
            "awaySamples": self.samples,
            "awayMisses": self.misses,
            "homeSamples": self.home_samples,
            "homeMisses": self.home_misses,
            "mostMissesAway": self.mostly_away,
            "basis": (
                "holiday nights and travel check-ins; a reading is away if any night in it was"
            ),
        }


@dataclass(frozen=True)
class VerdictDay:
    calendar_date: date
    verdict: str | None


@dataclass(frozen=True)
class RedDayEvidence:
    calendar_date: date
    recovery_time_min: int | None = None
    acute_load: float | None = None
    hrv_ms: int | None = None
    hrv_status: str | None = None
    hrv_floor_ms: float | None = None
    resting_heart_rate_bpm: int | None = None
    resting_hr_ceiling_bpm: float | None = None
    check_in_reasons: tuple[str, ...] = ()
    # Batch 270/271: Garmin's floor moved against a reading that held, so this
    # day's Red is a measurement artifact rather than strain. Computed by the
    # one shared detector, so this and the morning verdict's Red gate cannot
    # disagree about what an artifact is.
    band_artifact: bool = False
    band_artifact_reason: str | None = None


@dataclass(frozen=True)
class RedMorningQualification:
    calendar_date: date
    counts_toward_cluster: bool
    classification: str
    explanation_sources: tuple[str, ...]
    evidence: RedDayEvidence | None = None

    def to_packet(self) -> dict[str, Any]:
        evidence = self.evidence
        check_in_reasons = evidence.check_in_reasons if evidence else ()
        return {
            "date": self.calendar_date.isoformat(),
            "countsTowardCluster": self.counts_toward_cluster,
            "classification": self.classification,
            "explanationSources": list(self.explanation_sources),
            "physiology": {
                "recoveryTimeMin": evidence.recovery_time_min if evidence else None,
                "acuteLoad": evidence.acute_load if evidence else None,
                "hrvMs": evidence.hrv_ms if evidence else None,
                "hrvStatus": evidence.hrv_status if evidence else None,
                "hrvFloorMs": evidence.hrv_floor_ms if evidence else None,
                "restingHeartRateBpm": (evidence.resting_heart_rate_bpm if evidence else None),
                "restingHrCeilingBpm": (evidence.resting_hr_ceiling_bpm if evidence else None),
            },
            # Batch 270: the reason is inspectable rather than inferred — the
            # day says for itself whether Garmin's floor moved under a reading
            # that held, and what the detector saw when it decided that.
            "garminBandArtifact": {
                "detected": bool(evidence.band_artifact) if evidence else False,
                "reason": evidence.band_artifact_reason if evidence else None,
            },
            "checkInReasons": list(check_in_reasons),
            "acuteExogenousReasons": [
                reason for reason in check_in_reasons if reason in _ACUTE_EXOGENOUS_CHECK_IN_CAUSES
            ],
            "endogenousTrainingReasons": [
                reason
                for reason in check_in_reasons
                if reason in _ENDOGENOUS_TRAINING_CHECK_IN_CAUSES
            ],
        }


@dataclass(frozen=True)
class ScheduledRecoveryBlock:
    name: str
    block_type: str
    start_date: date
    end_date: date

    def to_packet(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "blockType": self.block_type,
            "startDate": self.start_date.isoformat(),
            "endDate": self.end_date.isoformat(),
        }


@dataclass(frozen=True)
class RecordedTrainingContext:
    """A recorded explanation for a stretch of days, and — for a check-in tag —
    the words that produced it.

    ``matched_text`` is Batch 212's provenance: when Mark asked what "illness
    context" meant on 2026-08-14 the coach could not tell him, because the reason
    the tag existed (one word in his own note) was nowhere in the packet. Carrying
    the matched phrase means a tag can always be explained, and a wrong one can be
    recognised as wrong rather than merely denied. ``None`` for a
    ``holiday_plan`` row, which comes from the plan rather than from prose.
    """

    start_date: date
    end_date: date
    reason: str
    source: Literal["holiday_plan", "morning_check_in", "symptom_answer"]
    matched_text: str | None = None

    def to_packet(self) -> dict[str, Any]:
        packet: dict[str, Any] = {
            "startDate": self.start_date.isoformat(),
            "endDate": self.end_date.isoformat(),
            "reason": self.reason,
            "source": self.source,
        }
        if self.source == "morning_check_in":
            packet["matchedText"] = self.matched_text
            # Batch 297: the notes reader's quote of his note, not a pattern match.
            # Batch 419: the row's date is the morning he wrote, not the day he wrote about.
            packet["basis"] = (
                "his words in the check-in note, as the notes reader quoted them; startDate is "
                "the morning he wrote it, not the day it happened"
            )
        elif self.source == "symptom_answer":
            # Batch 294: a tap, not a phrase, so there is nothing to mis-read.
            packet["matchedText"] = self.matched_text
            packet["basis"] = "his answer to the check-in's symptom question"
        return packet


@dataclass(frozen=True)
class ChronicActionSignal:
    triggered: bool
    trigger_sources: tuple[str, ...] = ()
    recovery_markers: tuple[str, ...] = ()
    red_morning_count: int = 0
    red_morning_observed_count: int = 0
    red_morning_qualifications: tuple[RedMorningQualification, ...] = ()
    reasons: tuple[str, ...] = ()
    kind: Literal["deload_proposal", "rearrange_proposal"] = "deload_proposal"
    proposal_window_days: int = CHRONIC_DELOAD_WINDOW_DAYS
    suppressed_by_plan: bool = False
    scheduled_recovery_blocks: tuple[ScheduledRecoveryBlock, ...] = ()
    recorded_training_context: tuple[RecordedTrainingContext, ...] = ()

    def to_packet(self) -> dict[str, Any]:
        return {
            "triggered": self.triggered,
            "kind": self.kind,
            "proposalWindowDays": self.proposal_window_days,
            "triggerSources": list(self.trigger_sources),
            "recoveryMarkers": list(self.recovery_markers),
            "redMorningCount": self.red_morning_count,
            "redMorningObservedCount": self.red_morning_observed_count,
            "redMorningThreshold": CHRONIC_ACTION_RED_THRESHOLD,
            "redMorningWindowDays": CHRONIC_ACTION_RED_WINDOW_DAYS,
            "acuteRedExclusionLimit": ACUTE_RED_EXCLUSION_LIMIT,
            "acuteRedExclusionMaxAgeDays": ACUTE_RED_EXCLUSION_MAX_AGE_DAYS,
            "trainingDebtExclusionLimit": TRAINING_DEBT_EXCLUSION_LIMIT,
            "trainingDebtExclusionMaxAgeDays": TRAINING_DEBT_EXCLUSION_MAX_AGE_DAYS,
            "redMorningExclusionLimit": RED_MORNING_EXCLUSION_LIMIT,
            "bandArtifactExclusionLimit": BAND_ARTIFACT_EXCLUSION_LIMIT,
            "trainingDebtCorroboratingAcuteLoadMin": (TRAINING_DEBT_CORROBORATING_ACUTE_LOAD_MIN),
            "redMorningQualifications": [
                item.to_packet() for item in self.red_morning_qualifications
            ],
            "reasons": list(self.reasons),
            "suppressedByPlan": self.suppressed_by_plan,
            "scheduledRecoveryBlocks": [
                block.to_packet() for block in self.scheduled_recovery_blocks
            ],
            "recordedTrainingContext": [
                item.to_packet() for item in self.recorded_training_context
            ],
            "deliveryContract": (
                "restructure_preview_apply"
                if self.kind == "rearrange_proposal"
                else "propose_approve_push"
            ),
            "humanApprovalRequired": True,
            "verdictImpact": "none",
        }


@dataclass(frozen=True)
class EvidenceWindow:
    start_date: date
    end_date: date
    weeks: int
    nights_observed: int
    nights_required: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "startDate": self.start_date.isoformat(),
            "endDate": self.end_date.isoformat(),
            "weeks": self.weeks,
            "nightsObserved": self.nights_observed,
            "nightsRequired": self.nights_required,
        }


@dataclass(frozen=True)
class SuggestionDriver:
    driver: str
    label: str
    coefficient: float
    sample_count: int
    summary: str | None
    # Batch 231: a correlation travels with what it is worth; ``confounds`` names
    # why it might not mean what it looks like. Batch 249 replaced the
    # ``confidence`` word with the numbers it was standing in for: the
    # calendar-adjusted association and its 95% interval.
    confounds: tuple[str, ...] = ()
    adjusted_coefficient: float | None = None
    interval_low: float | None = None
    interval_high: float | None = None
    evidence_sentence: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "driver": self.driver,
            "label": self.label,
            "coefficient": self.coefficient,
            "sampleCount": self.sample_count,
            "summary": self.summary,
            "confounds": list(self.confounds),
            "adjustedCoefficient": self.adjusted_coefficient,
            "intervalLow": self.interval_low,
            "intervalHigh": self.interval_high,
            "evidenceSentence": self.evidence_sentence,
        }


@dataclass(frozen=True)
class ChronicSuggestion:
    id: str
    metric_key: str
    label: str
    title: str
    summary: str
    tone: SuggestionTone
    priority: int
    evidence: list[str]
    actions: list[str]
    driver: SuggestionDriver | None = None
    rotation: RemRotation | None = None
    away: AwaySplit | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "metricKey": self.metric_key,
            "label": self.label,
            "title": self.title,
            "summary": self.summary,
            "tone": self.tone,
            "priority": self.priority,
            "evidence": self.evidence,
            "actions": self.actions,
            "driver": self.driver.to_dict() if self.driver else None,
            "rotation": self.rotation.to_dict() if self.rotation else None,
            "recordedAway": self.away.to_dict() if self.away else None,
        }


@dataclass(frozen=True)
class ChronicSuggestionResult:
    status: SuggestionStatus
    headline: str
    summary: str
    evidence_window: EvidenceWindow
    items: list[ChronicSuggestion] = field(default_factory=list)
    action_signal: ChronicActionSignal = field(
        default_factory=lambda: ChronicActionSignal(triggered=False)
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "headline": self.headline,
            "summary": self.summary,
            "evidenceWindow": self.evidence_window.to_dict(),
            "items": [item.to_dict() for item in self.items],
        }


_DRIVER_LABELS = {
    "prev_day_training_load": "training load",
    "overnight_low_c": "warm overnight weather",
    "overnight_wind_max_mph": "overnight wind",
    # Decision #429: without these three the label fell back to the key, and on 18 Oct
    # 2026 the card told Mark that "bedroom mean temp c" tracked his HRV.
    "bedroom_mean_temp_c": "bedroom temperature",
    "bedroom_min_temp_c": "the bedroom's overnight low",
    "bedroom_max_temp_c": "the bedroom's overnight peak",
    "bedroom_warning_minutes": "time above 19.5C",
    "bedroom_critical_minutes": "time above 20C",
    "bedroom_fan_ran_minutes": "fan runtime",
    "bedroom_peak_fan_speed": "fan speed",
    "prev_day_stress_avg": "the previous day's stress",
    "resting_heart_rate_bpm": "resting heart rate",
    "sleep_stress_avg": "sleep stress",
}


def driver_label(driver: str) -> str:
    """A measured driver's key in words Mark can read (Batch 382 uses it in a notice)."""

    return _DRIVER_LABELS.get(driver, driver.replace("_", " "))


_BASELINE_SPECS: dict[str, tuple[str, Literal["higher", "lower"]]] = {
    "sleep_score": ("Sleep score", "higher"),
    # Batch 369.3: REM against his own usual range, not the age band.
    "rem_sleep_pct": ("REM sleep", "higher"),
    "age_adjusted_sleep_score": ("Age-adjusted sleep", "higher"),
    "readiness_score": ("Readiness", "higher"),
    "hrv_7_day_avg_ms": ("HRV (7-day)", "higher"),
    "resting_heart_rate_bpm": ("Resting HR", "lower"),
}

_PROTECTED_METRICS = {
    "sleep_duration_hours",
    "rem_sleep_pct",
    "deep_sleep_pct",
    "awake_sleep_pct",
    "restless_moments_count",
    "sleep_score",
    "age_adjusted_sleep_score",
}


def build_chronic_pattern_suggestions(
    *,
    sleeps: Sequence[SleepNight],
    recovery_days: Sequence[RecoveryDay],
    baselines: Mapping[str, BaselineBand],
    driver_outcomes: Mapping[str, Sequence[DriverCorrelation]],
    age: int | None,
    sex: str | None,
    sleep_protocol: Mapping[str, Any] | None,
    as_of: date,
    standing_habits: Mapping[str, Any] | None = None,
    window_days: int = WINDOW_DAYS,
    recent_verdicts: Sequence[VerdictDay] = (),
    red_day_evidence: Mapping[date, RedDayEvidence] | None = None,
    scheduled_recovery_blocks: Sequence[ScheduledRecoveryBlock] = (),
    recorded_training_context: Sequence[RecordedTrainingContext] = (),
    rem_rotation: RemRotation | None = None,
    away_nights: Collection[date] = (),
) -> ChronicSuggestionResult:
    """Detect repeated below-norm/baseline misses and map them to actions.

    ``away_nights`` are wake dates he is on record as sleeping away
    (``services.away_nights``). The service passes them from six days before the
    window as well, because a 7-day reading at the window's start still averages
    those nights; the recorded contexts inside the window add theirs.
    """
    start = as_of - timedelta(days=window_days - 1)
    away = frozenset(away_nights) | _away_wake_dates(recorded_training_context)
    window = EvidenceWindow(
        start_date=start,
        end_date=as_of,
        weeks=max(1, round(window_days / 7)),
        nights_observed=len([row for row in sleeps if start <= row.calendar_date <= as_of]),
        nights_required=MIN_OBSERVED_NIGHTS,
    )
    if window.nights_observed < MIN_OBSERVED_NIGHTS:
        return ChronicSuggestionResult(
            status="insufficient_history",
            headline="Not enough recent sleep history yet",
            summary=(
                f"{window.nights_observed} nights are available in the last {window.weeks} weeks; "
                f"{MIN_OBSERVED_NIGHTS} are needed before the app calls a chronic pattern."
            ),
            evidence_window=window,
            action_signal=_chronic_action_signal(
                [],
                recent_verdicts,
                as_of=as_of,
                red_day_evidence=red_day_evidence,
                scheduled_recovery_blocks=scheduled_recovery_blocks,
                recorded_training_context=recorded_training_context,
            ),
        )

    flags = _age_norm_flags(sleeps, age=age, sex=sex, start=start, end=as_of, away_nights=away)
    flags.extend(
        _baseline_flags(sleeps, recovery_days, baselines, start=start, end=as_of, away_nights=away)
    )
    chronic = [
        flag
        for flag in flags
        if flag.samples >= MIN_METRIC_SAMPLES and flag.misses >= _miss_threshold(flag.samples)
    ]
    chronic.sort(key=lambda flag: (flag.miss_ratio, flag.misses), reverse=True)
    action_signal = _chronic_action_signal(
        chronic,
        recent_verdicts,
        as_of=as_of,
        red_day_evidence=red_day_evidence,
        scheduled_recovery_blocks=scheduled_recovery_blocks,
        recorded_training_context=recorded_training_context,
    )

    complied = complied_intervention_ids(standing_habits)
    suggestions = [
        _suggestion(
            flag,
            index=index,
            # Decision #429: when most misses include nights away, the lever that
            # tracks the metric is not presented as the thing to change.
            driver=None if flag.mostly_away else _lever_for_flag(flag, driver_outcomes),
            protocol=sleep_protocol,
            as_of=as_of,
            rem_rotation=rem_rotation,
            complied_intervention_ids=complied,
        )
        for index, flag in enumerate(chronic[:3])
    ]
    if not suggestions:
        return ChronicSuggestionResult(
            status="clear",
            headline="No chronic sleep pattern flagged",
            summary=(
                f"The last {window.weeks} weeks have enough history, but no sleep metric missed "
                "its age norm or personal band often enough to call it chronic."
            ),
            evidence_window=window,
            action_signal=action_signal,
        )
    return ChronicSuggestionResult(
        status="active",
        headline="Chronic sleep patterns to work on",
        summary=(
            f"{len(suggestions)} repeated pattern{'s' if len(suggestions) != 1 else ''} "
            f"stood out across {window.nights_observed} recent nights."
        ),
        evidence_window=window,
        items=suggestions,
        action_signal=action_signal,
    )


class ChronicPatternSuggestionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def suggestions(
        self,
        player: Profile,
        *,
        as_of: date,
        driver_outcomes: Mapping[str, Sequence[DriverCorrelation]],
        sleep_protocol: Mapping[str, Any] | None = None,
        standing_habits: Mapping[str, Any] | None = None,
        current_verdict: str | None = None,
        rem_rotation: RemRotation | None = None,
    ) -> ChronicSuggestionResult:
        start = as_of - timedelta(days=WINDOW_DAYS - 1)
        sleep_rows = (
            (
                await self.session.execute(
                    select(Sleep)
                    .options(without_sleep_raw_payload())
                    .where(
                        Sleep.user_id == player.id,
                        Sleep.calendar_date >= start,
                        Sleep.calendar_date <= as_of,
                    )
                    .order_by(Sleep.calendar_date.asc())
                )
            )
            .scalars()
            .all()
        )
        # Morning, not settled (Batch 205 / CI191-02). These rows become the
        # RecoveryDay/RedDayEvidence series behind the Red-morning cluster and
        # its expected-training-debt exclusion. Tested against the settled
        # clock, that exclusion ran backwards: the harder Mark trained, the more
        # that day's training inflated the debt, and the likelier his Red was
        # excused as expected.
        # Batch 285: ``_recovery_day`` reads ten typed fields; the document stays behind.
        metric_rows = prefer_morning(
            (
                await self.session.execute(
                    select(DailyMetric)
                    .options(without_daily_metric_raw_payload())
                    .where(
                        DailyMetric.user_id == player.id,
                        DailyMetric.calendar_date >= start,
                        DailyMetric.calendar_date <= as_of,
                    )
                    .order_by(DailyMetric.calendar_date.asc())
                )
            )
            .scalars()
            .all()
        )
        profile_section = await self._profile_section(player.id)
        age = _profile_age(profile_section)
        sex = _profile_sex(profile_section)
        baseline_bands = await self._baselines(player.id)
        manual_rows = await self._manual_entries(player.id, start=start, end=as_of)
        readings = await NotesReaderService(self.session).readings_for(manual_rows)
        recent_verdicts = await self._recent_verdicts(
            player.id, as_of=as_of, timezone_name=player.timezone
        )
        if current_verdict is not None:
            recent_verdicts = [row for row in recent_verdicts if row.calendar_date != as_of] + [
                VerdictDay(calendar_date=as_of, verdict=current_verdict)
            ]
        recovery_days = [_recovery_day(row) for row in metric_rows]
        return build_chronic_pattern_suggestions(
            sleeps=[_sleep_night(row, age=age, sex=sex) for row in sleep_rows],
            recovery_days=recovery_days,
            baselines=baseline_bands,
            driver_outcomes=driver_outcomes,
            age=age,
            sex=sex,
            sleep_protocol=sleep_protocol,
            as_of=as_of,
            standing_habits=standing_habits,
            recent_verdicts=recent_verdicts,
            red_day_evidence=_red_day_evidence(
                recovery_days,
                manual_rows=manual_rows,
                baselines=baseline_bands,
                readings=readings,
            ),
            scheduled_recovery_blocks=await self._scheduled_recovery_blocks(player.id, as_of=as_of),
            recorded_training_context=await self._recorded_training_context(
                player.id,
                start=start,
                end=as_of,
                manual_rows=manual_rows,
                readings=readings,
            ),
            rem_rotation=rem_rotation,
            # Decision #429: from six days before the window, because a 7-day reading
            # on its first morning still averages those nights.
            away_nights=await recorded_away_wake_dates(
                self.session,
                player.id,
                start=start - timedelta(days=MAX_NIGHTS_PER_READING - 1),
                end=as_of,
            ),
        )

    async def _manual_entries(
        self, user_id: uuid.UUID, *, start: date, end: date
    ) -> list[ManualEntry]:
        rows = await self.session.execute(
            select(ManualEntry)
            .where(
                ManualEntry.user_id == user_id,
                ManualEntry.entry_date >= start,
                ManualEntry.entry_date <= end,
                ManualEntry.planned_workout_id.is_(None),
                ManualEntry.activity_id.is_(None),
            )
            .order_by(ManualEntry.entry_date.asc(), ManualEntry.entry_at_utc.asc())
        )
        return list(rows.scalars().all())

    async def _scheduled_recovery_blocks(
        self, user_id: uuid.UUID, *, as_of: date
    ) -> list[ScheduledRecoveryBlock]:
        end = as_of + timedelta(days=CHRONIC_DELOAD_WINDOW_DAYS - 1)
        rows = (
            (
                await self.session.execute(
                    select(PlanBlock)
                    .join(PlannedWorkout, PlannedWorkout.plan_block_id == PlanBlock.id)
                    .where(
                        PlanBlock.user_id == user_id,
                        func.lower(PlanBlock.block_type).in_(_PLANNED_RECOVERY_BLOCK_TYPES),
                        PlanBlock.start_date <= end,
                        PlanBlock.end_date >= as_of,
                        PlannedWorkout.user_id == user_id,
                        PlannedWorkout.is_active.is_(True),
                        PlannedWorkout.status == "planned",
                        PlannedWorkout.workout_date >= as_of,
                        PlannedWorkout.workout_date <= end,
                    )
                    .order_by(PlanBlock.start_date.asc(), PlanBlock.name.asc())
                )
            )
            .scalars()
            .unique()
            .all()
        )
        return [
            ScheduledRecoveryBlock(
                name=row.name,
                block_type=str(row.block_type or "").lower(),
                start_date=row.start_date,
                end_date=row.end_date,
            )
            for row in rows
        ]

    async def _recorded_training_context(
        self,
        user_id: uuid.UUID,
        *,
        start: date,
        end: date,
        manual_rows: Sequence[ManualEntry],
        readings: Sequence[CheckInReading] = (),
    ) -> list[RecordedTrainingContext]:
        recorded = _check_in_training_context(manual_rows, readings)
        row = await self.session.scalar(
            select(KnowledgeBase).where(
                KnowledgeBase.user_id == user_id,
                KnowledgeBase.section == HOLIDAY_WINDOWS_SECTION,
                KnowledgeBase.is_active.is_(True),
            )
        )
        for window_start, window_end in stored_holiday_windows(row.content if row else None):
            if window_start <= end and window_end >= start:
                recorded.append(
                    RecordedTrainingContext(
                        start_date=window_start,
                        end_date=window_end,
                        reason="holiday",
                        source="holiday_plan",
                    )
                )
        return sorted(
            recorded,
            key=lambda item: (item.start_date, item.end_date, item.reason, item.source),
        )

    async def _profile_section(self, user_id: uuid.UUID) -> Mapping[str, Any]:
        row = await self.session.scalar(
            select(KnowledgeBase).where(
                KnowledgeBase.user_id == user_id,
                KnowledgeBase.section == "profile",
                KnowledgeBase.is_active.is_(True),
            )
        )
        return row.content if row and isinstance(row.content, dict) else {}

    async def _profile_age(self, user_id: uuid.UUID) -> int | None:
        return _profile_age(await self._profile_section(user_id))

    async def _profile_sex(self, user_id: uuid.UUID) -> str | None:
        return _profile_sex(await self._profile_section(user_id))

    async def _baselines(self, user_id: uuid.UUID) -> dict[str, BaselineBand]:
        rows = (
            (
                await self.session.execute(
                    select(MetricBaseline).where(MetricBaseline.user_id == user_id)
                )
            )
            .scalars()
            .all()
        )
        selected: dict[str, MetricBaseline] = {}
        for row in rows:
            existing = selected.get(row.metric_key)
            if existing is None or row.source == "db_history":
                selected[row.metric_key] = row
        return {
            key: BaselineBand(
                metric_key=row.metric_key,
                label=row.metric_label,
                lower_quartile=row.lower_quartile_value,
                upper_quartile=row.upper_quartile_value,
                median=row.median_value,
                mean=row.mean_value,
                sample_count=row.sample_count,
            )
            for key, row in selected.items()
        }

    async def _recent_verdicts(
        self, user_id: uuid.UUID, *, as_of: date, timezone_name: str
    ) -> list[VerdictDay]:
        """The colours Mark was actually shown, not whichever row is newest.

        CI191-02 consequence 3: an evening regeneration could rewrite the colour
        this Red cluster counts. ``delivered_verdicts`` pins each date to its
        morning read.
        """
        start = as_of - timedelta(days=CHRONIC_ACTION_RED_WINDOW_DAYS - 1)
        rows = (
            (
                await self.session.execute(
                    select(Analysis)
                    .where(
                        Analysis.user_id == user_id,
                        Analysis.analysis_type == "morning",
                        Analysis.subject_date >= start,
                        Analysis.subject_date <= as_of,
                    )
                    .order_by(
                        Analysis.subject_date.asc(),
                        Analysis.generated_at_utc.asc(),
                        Analysis.created_at.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        by_date = delivered_verdicts(rows, timezone_name=timezone_name)
        return [VerdictDay(calendar_date=day, verdict=by_date[day]) for day in sorted(by_date)]


def _profile_age(profile_section: Mapping[str, Any]) -> int | None:
    value = profile_section.get("age")
    return int(value) if isinstance(value, int | float) else None


def _profile_sex(profile_section: Mapping[str, Any]) -> str | None:
    value = profile_section.get("sex")
    return value if isinstance(value, str) else None


def _sleep_night(row: Sleep, *, age: int | None = None, sex: str | None = None) -> SleepNight:
    return SleepNight(
        calendar_date=row.calendar_date,
        score=row.score,
        age_adjusted_score=age_adjusted_sleep_score_for_row(row, age=age, sex=sex),
        duration_sec=row.duration_sec,
        deep_sleep_sec=row.deep_sleep_sec,
        light_sleep_sec=row.light_sleep_sec,
        rem_sleep_sec=row.rem_sleep_sec,
        awake_sleep_sec=row.awake_sleep_sec,
        restless_moments_count=row.restless_moments_count,
        resting_heart_rate_bpm=row.resting_heart_rate_bpm,
    )


def _recovery_day(row: DailyMetric) -> RecoveryDay:
    return RecoveryDay(
        calendar_date=row.calendar_date,
        readiness_score=row.readiness_score,
        hrv_7_day_avg_ms=row.hrv_weekly_avg_ms,
        resting_heart_rate_bpm=row.resting_heart_rate_bpm,
        recovery_time_min=row.recovery_time_min,
        acute_load=row.acute_load,
        hrv_last_night_avg_ms=row.hrv_last_night_avg_ms,
        hrv_status=row.hrv_status,
        hrv_baseline_low_ms=row.hrv_baseline_low_ms,
        hrv_baseline_high_ms=row.hrv_baseline_high_ms,
    )


def _away_wake_dates(contexts: Sequence[RecordedTrainingContext]) -> frozenset[date]:
    """The nights the recorded contexts place him away from home (Decision #429).

    A holiday's nights are its evenings to the day before it ends; a travel check-in
    speaks for the night ending on its own date. Alcohol, illness and training load
    are recorded contexts too, but he slept at home.
    """

    away: set[date] = set()
    for item in contexts:
        if item.reason not in AWAY_REASONS:
            continue
        if item.source == "holiday_plan":
            away.update(holiday_wake_dates(item.start_date, item.end_date))
        else:
            away.add(item.end_date)
    return frozenset(away)


def _with_answered_illness(reasons: tuple[str, ...], *, answered: bool) -> tuple[str, ...]:
    """Add ``illness`` for a tapped symptom answer, keeping the vocabulary's order."""

    if not answered or "illness" in reasons:
        return reasons
    return tuple(sorted((*reasons, "illness"), key=CHECK_IN_CAUSE_ORDER.index))


def _check_in_training_context(
    manual_rows: Sequence[ManualEntry],
    readings: Sequence[CheckInReading] = (),
) -> list[RecordedTrainingContext]:
    recorded: list[RecordedTrainingContext] = []
    seen: set[tuple[date, str]] = set()
    # Batch 294: a tapped cold, fever or chest infection is the day's illness record
    # before any phrase is, so a note matching "illness" the same day adds nothing.
    for row in manual_rows:
        if row.symptoms not in ILLNESS_SYMPTOM_ANSWERS or (row.entry_date, "illness") in seen:
            continue
        seen.add((row.entry_date, "illness"))
        recorded.append(
            RecordedTrainingContext(
                start_date=row.entry_date,
                end_date=row.entry_date,
                reason="illness",
                source="symptom_answer",
                matched_text=SYMPTOM_LABELS[str(row.symptoms)],
            )
        )
    current = current_readings(manual_rows, readings)
    for row in manual_rows:
        reading = current.get(row.id)
        if reading is None:
            continue
        for cause, matched in reading_causes(reading):
            key = (row.entry_date, cause)
            if key in seen:
                continue
            seen.add(key)
            recorded.append(
                RecordedTrainingContext(
                    start_date=row.entry_date,
                    end_date=row.entry_date,
                    reason=cause,
                    source="morning_check_in",
                    matched_text=matched,
                )
            )
    return recorded


def _red_day_evidence(
    recovery_days: Sequence[RecoveryDay],
    *,
    manual_rows: Sequence[ManualEntry],
    baselines: Mapping[str, BaselineBand],
    readings: Sequence[CheckInReading] = (),
) -> dict[date, RedDayEvidence]:
    # Batch 297: the causes each day's notes carry, from the reader's stored readings.
    causes_by_date: dict[date, list[str]] = {}
    current = current_readings(manual_rows, readings)
    # Batch 294: a symptom answer counts as the ``illness`` cause, inside Batch 194's
    # bounds like a written one (newest only, two days, never beside strained HRV/RHR).
    illness_answered: set[date] = set()
    for manual_row in manual_rows:
        reading = current.get(manual_row.id)
        if reading is not None:
            day_causes = causes_by_date.setdefault(manual_row.entry_date, [])
            day_causes.extend(
                cause for cause, _ in reading_causes(reading) if cause not in day_causes
            )
        if manual_row.symptoms in ILLNESS_SYMPTOM_ANSWERS:
            illness_answered.add(manual_row.entry_date)

    hrv_baseline = baselines.get("hrv_7_day_avg_ms")
    rhr_baseline = baselines.get("resting_heart_rate_bpm")
    evidence: dict[date, RedDayEvidence] = {}
    ordered = sorted(recovery_days, key=lambda row: row.calendar_date)
    for recovery_day in ordered:
        # The 28-day RecoveryDay series already covers the detector's 14-day band
        # reference for every day inside the 7-day cluster window, so this needs
        # no query and no extra column.
        recalibration = detect_hrv_recalibration(
            recovery_day,
            [row for row in ordered if row.calendar_date < recovery_day.calendar_date],
        )
        evidence[recovery_day.calendar_date] = RedDayEvidence(
            calendar_date=recovery_day.calendar_date,
            recovery_time_min=recovery_day.recovery_time_min,
            acute_load=recovery_day.acute_load,
            hrv_ms=recovery_day.hrv_7_day_avg_ms or recovery_day.hrv_last_night_avg_ms,
            hrv_status=recovery_day.hrv_status,
            hrv_floor_ms=(
                float(recovery_day.hrv_baseline_low_ms)
                if recovery_day.hrv_baseline_low_ms is not None
                else hrv_baseline.lower_quartile
                if hrv_baseline is not None
                else None
            ),
            resting_heart_rate_bpm=recovery_day.resting_heart_rate_bpm,
            resting_hr_ceiling_bpm=(
                rhr_baseline.upper_quartile if rhr_baseline is not None else None
            ),
            check_in_reasons=_with_answered_illness(
                tuple(
                    sorted(
                        causes_by_date.get(recovery_day.calendar_date, []),
                        key=CHECK_IN_CAUSE_ORDER.index,
                    )
                ),
                answered=recovery_day.calendar_date in illness_answered,
            ),
            band_artifact=is_band_artifact(recalibration),
            band_artifact_reason=(
                str(recalibration.get("reason")) if is_band_artifact(recalibration) else None
            ),
        )
    return evidence


def _age_norm_flags(
    sleeps: Sequence[SleepNight],
    *,
    age: int | None,
    sex: str | None,
    start: date,
    end: date,
    away_nights: frozenset[date] = frozenset(),
) -> list[PatternFlag]:
    grouped: dict[str, list[_Sample]] = {}
    for sleep in sleeps:
        if not start <= sleep.calendar_date <= end:
            continue
        comparison = build_age_comparison(
            age=age,
            sex=sex,
            vo2max=None,
            resting_heart_rate_bpm=None,
            hrv_overnight_ms=None,
            fitness_age=None,
            duration_sec=sleep.duration_sec,
            deep_sleep_sec=sleep.deep_sleep_sec,
            light_sleep_sec=sleep.light_sleep_sec,
            rem_sleep_sec=sleep.rem_sleep_sec,
            awake_sleep_sec=sleep.awake_sleep_sec,
            restless_moments_count=sleep.restless_moments_count,
        )
        for row in comparison.sleep_rows:
            # Light is not suggestion-driving (#132); Restless has no defensible
            # population band (Batch 61) — both stay out of age-norm flagging.
            # Batch 369.3 (ST363-07, HS361-03): nor REM. A wrist device against a lab
            # band "missed" on most nights, so the card was on by default; REM is
            # judged against his own usual range (``_baseline_flags``) instead.
            if row.metric_key in {"light_sleep_pct", "restless_moments_count", "rem_sleep_pct"}:
                continue
            if row.band_low is not None and row.band_high is not None:
                reference = (
                    f"healthy {row.age_band} range {row.band_low:g}–{row.band_high:g}{row.unit}"
                )
            else:
                reference = f"typical {row.age_band} value {row.age_average:g}{row.unit}"
            grouped.setdefault(row.metric_key, []).append(
                (
                    row.tone == "warn",
                    row.value,
                    row.label,
                    reference,
                    row.better_direction,
                    _includes_away_night(
                        sleep.calendar_date,
                        span=nights_per_reading(row.metric_key),
                        away_nights=away_nights,
                    ),
                )
            )
    return [_flag_from_group(key, "age_norm", values) for key, values in grouped.items()]


def _baseline_flags(
    sleeps: Sequence[SleepNight],
    recovery_days: Sequence[RecoveryDay],
    baselines: Mapping[str, BaselineBand],
    *,
    start: date,
    end: date,
    away_nights: frozenset[date] = frozenset(),
) -> list[PatternFlag]:
    values_by_key: dict[str, list[float | None]] = {
        "sleep_score": [float(row.score) if row.score is not None else None for row in sleeps],
        "age_adjusted_sleep_score": [
            float(row.age_adjusted_score) if row.age_adjusted_score is not None else None
            for row in sleeps
        ],
        "rem_sleep_pct": [rem_sleep_pct_for_row(row) for row in sleeps],
        "readiness_score": [
            float(row.readiness_score) if row.readiness_score is not None else None
            for row in recovery_days
        ],
        "hrv_7_day_avg_ms": [
            float(row.hrv_7_day_avg_ms) if row.hrv_7_day_avg_ms is not None else None
            for row in recovery_days
        ],
        "resting_heart_rate_bpm": [
            float(row.resting_heart_rate_bpm) if row.resting_heart_rate_bpm is not None else None
            for row in recovery_days
        ],
    }
    # Decision #429: the date each value belongs to, in the same order, so a sample can
    # say whether its reading includes a night away.
    sleep_row_dates = [row.calendar_date for row in sleeps]
    recovery_row_dates = [row.calendar_date for row in recovery_days]
    dates_by_key = {
        "sleep_score": sleep_row_dates,
        "age_adjusted_sleep_score": sleep_row_dates,
        "rem_sleep_pct": sleep_row_dates,
        "readiness_score": recovery_row_dates,
        "hrv_7_day_avg_ms": recovery_row_dates,
        "resting_heart_rate_bpm": recovery_row_dates,
    }
    # The date-window filtering happens before callers build the sequences in the
    # DB path. Pure tests may pass wider fixtures, so filter here too.
    sleep_dates = [row.calendar_date for row in sleeps if start <= row.calendar_date <= end]
    recovery_dates = [
        row.calendar_date for row in recovery_days if start <= row.calendar_date <= end
    ]
    valid_lengths = {
        "sleep_score": len(sleep_dates),
        "age_adjusted_sleep_score": len(sleep_dates),
        "rem_sleep_pct": len(sleep_dates),
        "readiness_score": len(recovery_dates),
        "hrv_7_day_avg_ms": len(recovery_dates),
        "resting_heart_rate_bpm": len(recovery_dates),
    }

    flags: list[PatternFlag] = []
    for key, (fallback_label, better) in _BASELINE_SPECS.items():
        baseline = baselines.get(key)
        if baseline is None:
            continue
        threshold = baseline.lower_quartile if better == "higher" else baseline.upper_quartile
        if threshold is None:
            continue
        span = nights_per_reading(key)
        samples: list[_Sample] = []
        dated_values = list(zip(dates_by_key[key], values_by_key[key], strict=True))
        # Batch 389: the edge as he reads it, whole and rounded inwards ("personal floor
        # 69", not 68.75). The miss is still judged on the stored edge, and inward rounding
        # gives the same answer for every whole-number reading.
        shown = (
            whole_range(key, threshold, None)[0]
            if better == "higher"
            else whole_range(key, None, threshold)[1]
        )
        for day, value in dated_values[: valid_lengths[key]]:
            if value is None:
                continue
            miss = value < threshold if better == "higher" else value > threshold
            comparator = (
                f"personal floor {shown:g}" if better == "higher" else f"personal ceiling {shown:g}"
            )
            if key == "rem_sleep_pct" and baseline.upper_quartile is not None:
                # Batch 369.3: in his words, rounded: "your usual 7–13%".
                comparator = f"your usual {threshold:.0f}–{baseline.upper_quartile:.0f}%"
            samples.append(
                (
                    miss,
                    value,
                    baseline.label or fallback_label,
                    comparator,
                    better,
                    _includes_away_night(day, span=span, away_nights=away_nights),
                )
            )
        if samples:
            flags.append(_flag_from_group(key, "personal_baseline", samples))
    return flags


def _flag_from_group(
    metric_key: str,
    source: Literal["age_norm", "personal_baseline"],
    values: Sequence[_Sample],
) -> PatternFlag:
    samples = len(values)
    misses = len([item for item in values if item[0]])
    latest_value = next((item[1] for item in reversed(values) if item[1] is not None), None)
    first = values[0]
    return PatternFlag(
        metric_key=metric_key,
        label=first[2],
        source=source,
        samples=samples,
        misses=misses,
        miss_ratio=misses / samples if samples else 0.0,
        comparator=first[3],
        latest_value=latest_value,
        better=first[4],
        away_samples=len([item for item in values if item[5]]),
        away_misses=len([item for item in values if item[0] and item[5]]),
        nights_per_reading=nights_per_reading(metric_key),
    )


def _miss_threshold(samples: int) -> int:
    return max(MIN_METRIC_SAMPLES, math.ceil(samples * 0.5))


def _chronic_action_signal(
    chronic_flags: Sequence[PatternFlag],
    recent_verdicts: Sequence[VerdictDay],
    *,
    as_of: date,
    red_day_evidence: Mapping[date, RedDayEvidence] | None = None,
    scheduled_recovery_blocks: Sequence[ScheduledRecoveryBlock] = (),
    recorded_training_context: Sequence[RecordedTrainingContext] = (),
) -> ChronicActionSignal:
    """Escalate chronic evidence to a deload and acute clusters to rearrange.

    A protected recovery marker must still miss its personal band on at least 70%
    of already-qualified samples before the seven-day deload path can fire. A
    clustered pair of Reds is a different, acute signal: each Red is first
    qualified using its same-day physiology and persisted check-in explanation,
    and a qualifying pair may only propose a week-preserving rearrangement.
    """

    recovery_flags = [
        flag
        for flag in chronic_flags
        if flag.source == "personal_baseline"
        and flag.metric_key in _RECOVERY_ACTION_METRICS
        and flag.samples >= MIN_METRIC_SAMPLES
        and flag.miss_ratio >= CHRONIC_ACTION_MISS_RATIO
    ]
    recovery_flags.sort(key=lambda flag: (flag.miss_ratio, flag.misses), reverse=True)

    verdict_start = as_of - timedelta(days=CHRONIC_ACTION_RED_WINDOW_DAYS - 1)
    latest_by_date: dict[date, str | None] = {}
    for row in recent_verdicts:
        if verdict_start <= row.calendar_date <= as_of:
            latest_by_date[row.calendar_date] = row.verdict
    evidence_by_date = red_day_evidence or {}
    red_days = [
        day
        for day, verdict in sorted(latest_by_date.items())
        if (verdict or "").strip().lower() == "red"
    ]
    # Acute check-in explanations are a bounded exception, never a permanent
    # veto. Work newest-first so the one available exclusion belongs to the most
    # recent still-live explanation; return the evidence in chronological order.
    red_exclusions_remaining = RED_MORNING_EXCLUSION_LIMIT
    # Batch 270: its own budget, deliberately not the shared one — see
    # BAND_ARTIFACT_EXCLUSION_LIMIT.
    band_artifact_exclusions_remaining = BAND_ARTIFACT_EXCLUSION_LIMIT
    qualifications_by_date: dict[date, RedMorningQualification] = {}
    for day in reversed(red_days):
        qualification = _qualify_red_morning(
            day,
            evidence_by_date.get(day),
            as_of=as_of,
            allow_acute_exclusion=red_exclusions_remaining > 0,
            allow_training_debt_exclusion=red_exclusions_remaining > 0,
            allow_band_artifact_exclusion=band_artifact_exclusions_remaining > 0,
        )
        qualifications_by_date[day] = qualification
        if qualification.classification in {
            "explained_by_acute_check_in",
            "expected_training_debt",
        }:
            red_exclusions_remaining -= 1
        elif qualification.classification == "garmin_band_artifact":
            band_artifact_exclusions_remaining -= 1
    qualifications = tuple(qualifications_by_date[day] for day in red_days)
    red_count = sum(1 for item in qualifications if item.counts_toward_cluster)

    trigger_sources: list[str] = []
    reasons: list[str] = []
    kind: Literal["deload_proposal", "rearrange_proposal"] = "deload_proposal"
    suppressed_by_plan = False
    if recovery_flags:
        trigger_sources.append("sustained_recovery_marker")
        markers = ", ".join(flag.label for flag in recovery_flags)
        reasons.append(
            f"{markers} missed the personal recovery band on at least "
            f"{CHRONIC_ACTION_MISS_RATIO * 100:.0f}% of measured days."
        )
    elif red_count >= CHRONIC_ACTION_RED_THRESHOLD:
        kind = "rearrange_proposal"
        trigger_sources.append("red_morning_cluster")
        reasons.append(
            # Batch 313: this reason reaches Mark in the coach chat; in the call's words.
            f"{red_count} unexplained or systemically strained still-recovering mornings occurred "
            f"inside the last {CHRONIC_ACTION_RED_WINDOW_DAYS} days; preserve the "
            "weekly mix by rearranging rather than reducing the week."
        )

    recovery_blocks = tuple(scheduled_recovery_blocks)
    if trigger_sources and recovery_blocks:
        suppressed_by_plan = True
        block_labels = ", ".join(f"{block.name} ({block.block_type})" for block in recovery_blocks)
        reasons.append(
            "No extra structural proposal because the plan already schedules "
            f"{block_labels} inside the seven-day action horizon."
        )

    return ChronicActionSignal(
        triggered=bool(trigger_sources) and not suppressed_by_plan,
        trigger_sources=tuple(trigger_sources),
        recovery_markers=tuple(flag.metric_key for flag in recovery_flags),
        red_morning_count=red_count,
        red_morning_observed_count=len(red_days),
        red_morning_qualifications=qualifications,
        reasons=tuple(reasons),
        kind=kind,
        suppressed_by_plan=suppressed_by_plan,
        scheduled_recovery_blocks=recovery_blocks,
        recorded_training_context=tuple(recorded_training_context),
    )


def _qualify_red_morning(
    calendar_date: date,
    evidence: RedDayEvidence | None,
    *,
    as_of: date,
    allow_acute_exclusion: bool,
    allow_training_debt_exclusion: bool,
    allow_band_artifact_exclusion: bool = True,
) -> RedMorningQualification:
    if evidence is None:
        return RedMorningQualification(
            calendar_date=calendar_date,
            counts_toward_cluster=True,
            classification="unexplained_red",
            explanation_sources=(),
            evidence=None,
        )

    # Batch 270: a Red produced by Garmin moving its own floor against a reading
    # that held is not strain, and it must be recognised *before* the check-in
    # paths — otherwise a day that also happens to carry an acute tag spends one
    # of the shared exclusions it never needed, and a day with no tag at all
    # falls straight past every exclusion to ``systemic_markers_strained``,
    # which is exactly what happened on two mornings running.
    if evidence.band_artifact:
        if not allow_band_artifact_exclusion:
            return RedMorningQualification(
                calendar_date=calendar_date,
                counts_toward_cluster=True,
                classification="band_artifact_exclusion_cap_reached",
                explanation_sources=("garmin_band_recalibration", "exclusion_cap"),
                evidence=evidence,
            )
        return RedMorningQualification(
            calendar_date=calendar_date,
            counts_toward_cluster=False,
            classification="garmin_band_artifact",
            explanation_sources=("garmin_band_recalibration",),
            evidence=evidence,
        )

    acute_reasons = tuple(
        reason for reason in evidence.check_in_reasons if reason in _ACUTE_EXOGENOUS_CHECK_IN_CAUSES
    )
    endogenous_reasons = tuple(
        reason
        for reason in evidence.check_in_reasons
        if reason in _ENDOGENOUS_TRAINING_CHECK_IN_CAUSES
    )

    hrv_status = str(evidence.hrv_status or "").strip().lower()
    hrv_crashed = evidence.hrv_ms is not None and (
        (evidence.hrv_floor_ms is not None and float(evidence.hrv_ms) < evidence.hrv_floor_ms)
        or hrv_status in {"unbalanced", "low", "poor"}
    )
    resting_hr_crashed = (
        evidence.resting_heart_rate_bpm is not None
        and evidence.resting_hr_ceiling_bpm is not None
        and float(evidence.resting_heart_rate_bpm) > evidence.resting_hr_ceiling_bpm
    )

    # Training load and deliberate recovery are the structural rail's signal,
    # not an acute excuse for suppressing it. If both acute and endogenous tags
    # are present, the endogenous signal wins.
    if endogenous_reasons:
        return RedMorningQualification(
            calendar_date=calendar_date,
            counts_toward_cluster=True,
            classification="endogenous_training_signal",
            explanation_sources=("morning_check_in", "endogenous_training_signal"),
            evidence=evidence,
        )

    if acute_reasons:
        if hrv_crashed or resting_hr_crashed:
            return RedMorningQualification(
                calendar_date=calendar_date,
                counts_toward_cluster=True,
                classification="acute_cause_with_systemic_strain",
                explanation_sources=("morning_check_in", "strained_physiology"),
                evidence=evidence,
            )
        if (as_of - calendar_date).days > ACUTE_RED_EXCLUSION_MAX_AGE_DAYS:
            return RedMorningQualification(
                calendar_date=calendar_date,
                counts_toward_cluster=True,
                classification="acute_check_in_expired",
                explanation_sources=("morning_check_in", "exclusion_expired"),
                evidence=evidence,
            )
        if not allow_acute_exclusion:
            return RedMorningQualification(
                calendar_date=calendar_date,
                counts_toward_cluster=True,
                classification="acute_exclusion_cap_reached",
                explanation_sources=("morning_check_in", "exclusion_cap"),
                evidence=evidence,
            )
        return RedMorningQualification(
            calendar_date=calendar_date,
            counts_toward_cluster=False,
            classification="explained_by_acute_check_in",
            explanation_sources=("morning_check_in",),
            evidence=evidence,
        )

    hrv_not_below_floor = evidence.hrv_ms is not None and (
        evidence.hrv_floor_ms is None or float(evidence.hrv_ms) >= evidence.hrv_floor_ms
    )
    hrv_intact = hrv_not_below_floor and hrv_status in _HEALTHY_HRV_STATES
    resting_hr_intact = (
        evidence.resting_heart_rate_bpm is not None
        and evidence.resting_hr_ceiling_bpm is not None
        and float(evidence.resting_heart_rate_bpm) <= evidence.resting_hr_ceiling_bpm
    )
    recovery_debt = (
        evidence.recovery_time_min is not None
        and evidence.recovery_time_min > RECOVERY_DEBT_EXPLAINED_MIN
    )
    if recovery_debt and hrv_intact and resting_hr_intact:
        training_load_corroborated = (
            evidence.acute_load is not None
            and evidence.acute_load >= TRAINING_DEBT_CORROBORATING_ACUTE_LOAD_MIN
        )
        if not training_load_corroborated:
            return RedMorningQualification(
                calendar_date=calendar_date,
                counts_toward_cluster=True,
                classification="uncorroborated_training_debt",
                explanation_sources=("recovery_debt", "missing_acute_load_corroboration"),
                evidence=evidence,
            )
        if (as_of - calendar_date).days > TRAINING_DEBT_EXCLUSION_MAX_AGE_DAYS:
            return RedMorningQualification(
                calendar_date=calendar_date,
                counts_toward_cluster=True,
                classification="training_debt_exclusion_expired",
                explanation_sources=("recovery_debt", "acute_load", "exclusion_expired"),
                evidence=evidence,
            )
        if not allow_training_debt_exclusion:
            return RedMorningQualification(
                calendar_date=calendar_date,
                counts_toward_cluster=True,
                classification="training_debt_exclusion_cap_reached",
                explanation_sources=("recovery_debt", "acute_load", "exclusion_cap"),
                evidence=evidence,
            )
        return RedMorningQualification(
            calendar_date=calendar_date,
            counts_toward_cluster=False,
            classification="expected_training_debt",
            explanation_sources=(
                "recovery_debt",
                "acute_load",
                "intact_hrv",
                "intact_resting_hr",
            ),
            evidence=evidence,
        )

    classification = (
        "systemic_markers_strained" if hrv_crashed or resting_hr_crashed else "unexplained_red"
    )
    return RedMorningQualification(
        calendar_date=calendar_date,
        counts_toward_cluster=True,
        classification=classification,
        explanation_sources=(),
        evidence=evidence,
    )


def _lever_for_flag(
    flag: PatternFlag, outcomes: Mapping[str, Sequence[DriverCorrelation]]
) -> SuggestionDriver | None:
    """The strongest actionable driver of this flag's *own* outcome, or nothing.

    Batch 231 replaced two defects here at once. The old ``_useful_drivers`` +
    ``_driver_for_flag`` pair ranked drivers of *sleep score* whatever the flag
    was, then overrode that ranking with a hardcoded preference for
    ``prev_day_training_load`` on a REM or duration miss — which is how a
    coefficient close to zero, one of the weakest of them, came to be described to
    Mark as "the strongest measured lever" on four consecutive mornings. Every gate now
    lives in :mod:`src.services.driver_levers`, and ``None`` is a legitimate and
    common answer.
    """
    evidence = select_lever(flag.metric_key, outcomes)
    if evidence is None:
        return None
    correlation = evidence.correlation
    return SuggestionDriver(
        driver=correlation.driver,
        label=_DRIVER_LABELS.get(correlation.driver, correlation.driver.replace("_", " ")),
        coefficient=correlation.coefficient,
        sample_count=correlation.sample_count,
        summary=correlation.summary,
        confounds=evidence.confounds,
        adjusted_coefficient=correlation.adjusted_coefficient,
        interval_low=correlation.interval_low,
        interval_high=correlation.interval_high,
        evidence_sentence=describe_evidence(correlation),
    )


def _suggestion(
    flag: PatternFlag,
    *,
    index: int,
    driver: SuggestionDriver | None,
    protocol: Mapping[str, Any] | None,
    as_of: date,
    rem_rotation: RemRotation | None,
    complied_intervention_ids: frozenset[str] = frozenset(),
) -> ChronicSuggestion:
    tone: SuggestionTone = "protect" if flag.miss_ratio >= 0.7 else "watch"
    evidence = [_count_line(flag)]
    if flag.latest_value is not None:
        evidence.append(f"Latest value: {_format_value(flag.latest_value)}.")
    if driver and driver.summary:
        evidence.append(driver.summary)
    # Batch 231: a caveat is evidence, not decoration, and it is appended after
    # the cap rather than competing for a slot — a confound that loses a
    # truncation race is a confound Mark never reads.
    evidence = evidence[:3]
    # Decision #429: where the misses fell is the first caveat on the count, so it
    # sits directly under it, on the far side of the cap like the confounds.
    away_line = _away_line(flag)
    if away_line is not None:
        evidence.insert(1, away_line)
    if driver:
        # Batch 249: the interval is the strength of the claim the summary has
        # just made, so it travels with the confounds on the far side of the cap
        # for the same reason they do.
        if driver.evidence_sentence:
            evidence.append(driver.evidence_sentence)
        evidence.extend(driver.confounds)
    actions, rotation = _actions_for(
        flag.metric_key,
        driver,
        protocol,
        as_of,
        rem_rotation=rem_rotation,
        complied_intervention_ids=complied_intervention_ids,
    )
    title = _title_for(flag)
    return ChronicSuggestion(
        id=f"chronic-{flag.metric_key}",
        metric_key=flag.metric_key,
        label=flag.label,
        title=title,
        summary=_summary_for(flag, driver),
        tone=tone,
        priority=index + 1,
        evidence=evidence,
        actions=actions[:3],
        driver=driver,
        rotation=rotation,
        away=AwaySplit.from_flag(flag),
    )


def _count_line(flag: PatternFlag) -> str:
    """The flag's headline count, in the unit one sample actually is.

    Decision #429: a 7-day reading is a morning's average of a week of nights, so
    calling each one a night made "11 of those 18" impossible to say plainly.
    """
    if flag.nights_per_reading > 1:
        return (
            f"On {flag.misses} of {flag.samples} mornings the "
            f"{flag.nights_per_reading}-day average missed {flag.comparator}."
        )
    return f"{flag.misses} of {flag.samples} measured nights missed {flag.comparator}."


def _away_line(flag: PatternFlag) -> str | None:
    """How the count divides between nights away and nights at home (Decision #429).

    Only when the window holds a reading that includes a recorded night away. The
    split is reported, never subtracted: the count above it still holds them all.
    """
    if flag.away_samples == 0:
        return None
    averaged = flag.nights_per_reading > 1
    if flag.away_misses == 0:
        away = (
            f"None of those {flag.misses} averages included nights you recorded as away"
            if averaged
            else f"None of those {flag.misses} were nights you recorded as away"
        )
    else:
        away = (
            f"{flag.away_misses} of those {flag.misses} averages still included nights "
            "you recorded as away"
            if averaged
            else f"{flag.away_misses} of those {flag.misses} "
            f"{'was a night' if flag.away_misses == 1 else 'were nights'} "
            "you recorded as away"
        )
    if flag.home_samples == 0:
        home = (
            "no morning in the window had a whole week at home"
            if averaged
            else "there were no nights at home in the window"
        )
    elif averaged:
        home = (
            f"of the {flag.home_samples} "
            f"{'morning' if flag.home_samples == 1 else 'mornings'} whose whole week was "
            f"at home, {flag.home_misses} missed it"
        )
    else:
        home = (
            f"of the {flag.home_samples} {'night' if flag.home_samples == 1 else 'nights'} "
            f"at home, {flag.home_misses} missed it"
        )
    return f"{away} (a holiday or travel); {home}."


def _title_for(flag: PatternFlag) -> str:
    if flag.metric_key == "rem_sleep_pct":
        return "Protect REM consistency"
    if flag.metric_key == "deep_sleep_pct":
        return "Protect early-night deep sleep"
    if flag.metric_key == "sleep_duration_hours":
        return "Lift total sleep time"
    if flag.metric_key in {"awake_sleep_pct", "restless_moments_count"}:
        return "Reduce overnight disruption"
    if flag.metric_key in {"sleep_score", "age_adjusted_sleep_score"}:
        return "Stabilise the overall sleep score"
    if flag.metric_key in {"hrv_7_day_avg_ms", "readiness_score"}:
        return "Protect recovery markers"
    if flag.metric_key == "resting_heart_rate_bpm":
        return "Keep resting HR inside range"
    return f"Work on {flag.label.lower()}"


def _summary_for(flag: PatternFlag, driver: SuggestionDriver | None) -> str:
    """State what was measured, and never more than that.

    Batch 231: the old wording called the chosen driver "the strongest measured
    lever" unconditionally — a claim the packet contradicted in the same object.
    The sentence now describes the measurement it is actually standing on: how
    closely the driver tracks the metric, over how many nights, and that it is an
    association rather than a cause. When nothing clears the bar in
    :mod:`src.services.driver_levers`, no driver is named at all.
    """
    basis = "age norm" if flag.source == "age_norm" else "personal baseline"
    opening = f"{flag.label} has repeatedly missed its {basis}"
    if flag.mostly_away:
        # Decision #429: a pattern made mostly of nights elsewhere cannot be answered
        # at home, so the card names no lever rather than the one that tracked it.
        where = (
            f"mostly around time away: {flag.away_misses} of the {flag.misses} missed "
            "averages still included nights you recorded as away"
            if flag.nights_per_reading > 1
            else f"mostly on nights away: {flag.away_misses} of the {flag.misses} misses "
            "were nights you recorded as away"
        )
        return (
            f"{opening}, but {where}. A pattern made mostly of time away says little "
            "about home, so no single lever is named."
        )
    if driver is None:
        return (
            f"{opening}; nothing measured tracks it closely enough to name a single "
            "lever, so keep the action narrow and measurable."
        )
    # Batch 249: "most closely" / "most closely so far" was the only visible
    # trace of a confidence word chosen from the size of the coefficient alone.
    # What Mark can act on is the sample and the range the data still allows, so
    # the evidence sentence carries those and the summary stops implying a
    # strength it never measured.
    return (
        f"{opening}; of everything measured, {driver.label} tracks it most closely "
        f"once the time of year is accounted for — an association in your own data, "
        "not a proven cause."
    )


def _actions_for(
    metric_key: str,
    driver: SuggestionDriver | None,
    protocol: Mapping[str, Any] | None,
    as_of: date,
    *,
    rem_rotation: RemRotation | None = None,
    complied_intervention_ids: frozenset[str] = frozenset(),
) -> tuple[list[str], RemRotation | None]:
    bedtime = _protocol_value(protocol, "bedtime", "23:15")
    seal = _protocol_value(protocol, "sealTargetTime", "22:00")
    breathing = _protocol_value(protocol, "coherenceBreathingTime", "20:00")
    snack = _protocol_value(protocol, "latestSnackTime", "21:30")

    rotation: RemRotation | None = None
    actions: list[str] = []
    if driver:
        if driver.driver.startswith("bedroom_") or driver.driver == "overnight_low_c":
            actions.append(
                f"Check Bedroom before the {seal} seal point and let Auto hold the pre-cool."
            )
        elif driver.driver == "prev_day_training_load":
            actions.append(
                "Treat high-load or late-training evenings as protect nights: shorten "
                "the admin tail and start wind-down earlier."
            )
        elif driver.driver == "prev_day_stress_avg":
            actions.append(f"Keep the {breathing} coherence-breathing slot non-negotiable.")

    if metric_key == "rem_sleep_pct":
        # Batch 72: a persistent REM miss gets a broader, rotating library handed
        # out one or two at a time — not the same static pair every week.
        if rem_rotation is not None:
            rem_actions = list(rem_rotation.actions)
            rotation = rem_rotation
        else:
            rem_actions, rotation = select_rem_interventions(
                as_of=as_of,
                protocol=protocol,
                driver_key=driver.driver if driver else None,
                complied_intervention_ids=complied_intervention_ids,
            )
        actions.extend(rem_actions)
    elif metric_key == "deep_sleep_pct":
        actions.append(
            f"Keep the final snack before {snack} and the room cool before the first cycle."
        )
        actions.append("Keep alcohol-free, heavy-food-free evenings around key training days.")
    elif metric_key == "sleep_duration_hours":
        actions.append(
            f"Use {bedtime} as a hard stop, not an aspiration, until duration normalises."
        )
        actions.append(
            "If the day ran late, protect the next morning rather than compressing sleep."
        )
    elif metric_key in {"awake_sleep_pct", "restless_moments_count"}:
        actions.append(
            f"Tighten the room setup by {seal}; disruption is the first thing to remove."
        )
        actions.append(f"Keep fluids/snack finished by {snack} so wake-ups have fewer triggers.")
    elif metric_key in {"sleep_score", "age_adjusted_sleep_score"}:
        actions.append(
            f"Run the full sleep protocol: breathing at {breathing}, seal by {seal}, bed {bedtime}."
        )
    elif metric_key in {"hrv_7_day_avg_ms", "readiness_score"}:
        actions.append(
            # Batch 313: Mark reads this beside last night's sleep; in the call's words.
            "Pair the suggestion with today's call; do not chase load."
        )
    elif metric_key == "resting_heart_rate_bpm":
        actions.append("Bias the evening toward cooling, hydration, and a clean wind-down.")

    # De-duplicate while preserving priority.
    deduped: list[str] = []
    for action in actions:
        if action not in deduped:
            deduped.append(action)
    return deduped, rotation


def _protocol_value(protocol: Mapping[str, Any] | None, key: str, fallback: str) -> str:
    if not protocol:
        return fallback
    value = protocol.get(key)
    return str(value) if isinstance(value, str | int | float) else fallback


def _format_value(value: float) -> str:
    rounded = round(value, 1)
    return str(int(rounded)) if rounded.is_integer() else f"{rounded:g}"

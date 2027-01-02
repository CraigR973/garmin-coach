"""The graded verdict: rate independent domains, then combine (Batch 295).

The rule ladder that set the colour until Batch 296 let the first matching rule decide
the day, so one marginal signal could turn a morning Red, and one HRV rule alone set more
than half of Mark's Red mornings (Batch 308 deleted it). The 28 Sep review
(``docs/reviews/verdict-grading-review-2026-09-28.md``) replaced that with graded
evidence, and this module is the engine:

1. **Floors first** (Batch 294): a reported symptom, an illness-grade HRV drop, or a
   resting-heart-rate jump of 7 bpm. They come from the acute rail
   (``morning_verdict.acute_physiology_rail``), the one place a floor is decided.
   Batch 303 adds the weakest floor: on an easy day back after a fever, or while a
   possible chest or heart mention in his note is unanswered, a hard session becomes
   an easy ride and the day is not Red.
2. **Rate each domain** ``none``, ``mild`` or ``marked`` against Mark's own normal,
   taking the worst signal inside it:

   * **autonomic** — last night's HRV, his 7-day HRV against his own baseline, and
     his resting heart rate. Since Batch 304 a 7-day dip is marked once it has lasted
     three mornings, or comes with last night under his acute floor. Since Batch 310,
     in the week after a holiday, a dip still catching up once his last two nights
     are back is a little off;
   * **sleep** — the sleep score and total sleep;
   * **load** — the acute:chronic ratio from Garmin's high (Batch 316), Garmin's
     recovery time before a hard session (Batch 316, except an unusual debt) and a hard
     yesterday before a hard session (Batch 305);
   * **subjective** — his check-in feel against his own mean and spread.

   Garmin readiness mostly restates his sleep and recovery time (it correlates strongly
   with both), so it never votes on its own: it can only confirm a mild
   sleep or load domain into a marked one. Because it restates them, that counts the
   same night twice, and since Batch 305 the engine says so: it is deliberate extra
   weight (Craig, 3 Oct 2026), limited to one domain. Garmin's HRV status and band are
   context for the brief and are not read here at all.
3. **Combine across domains**: Red when two or more are marked or he says he feels
   Rough; Amber when one is marked or two or more are mild; Green with the targets
   held when one is mild; Green otherwise.

Everything here is pure, like ``morning_verdict`` since Batch 245: callers supply
plain values and receive a deterministic result. Batch 295 built it beside the ladder
and replayed it over every stored morning (``tools/verdict_replay.py``); Batch 296
switched the colour to it; Batch 308 deleted the ladder.

Every line the engine uses is in :data:`THRESHOLDS`, with its value, unit, source and
reason, so the replay report, the provenance and the tests read the same numbers.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Final, Literal, Protocol

import structlog
from fastapi import HTTPException

from src.services.holiday_pause import (
    HolidayWindow,
    holiday_windows_away_overnight,
    holiday_windows_covering_date,
)
from src.services.sleep_history import SPO2_HRV_RELIABLE_FROM
from src.services.symptom_check import (
    EASING_BLOOD_PRESSURE,
    EASING_CHEST_FOLLOW_UP,
    EASING_CHEST_QUESTION,
    EASING_FEVER_FOLLOW_UP,
    EASING_FEVER_RETURN,
    EASING_KINDS,
)
from src.services.verdict_scaling import (
    TRANSFORM_SHORTER,
    TRANSFORM_TIRED_ZONE2,
    ir_has_vo2,
    ir_is_endurance,
)
from src.services.workout_categories import (
    DAY_CATEGORY_WEIGHTS,
    category_for_workout_type,
    is_bike_workout_type,
)
from src.services.workout_delivery import build_structured_workout_ir

Rating = Literal["none", "mild", "marked"]
RATING_ORDER: Final[dict[str, int]] = {"none": 0, "mild": 1, "marked": 2}

DOMAIN_AUTONOMIC: Final = "autonomic"
DOMAIN_SLEEP: Final = "sleep"
DOMAIN_LOAD: Final = "load"
DOMAIN_SUBJECTIVE: Final = "subjective"
DOMAINS: Final = (DOMAIN_AUTONOMIC, DOMAIN_SLEEP, DOMAIN_LOAD, DOMAIN_SUBJECTIVE)

FLOOR_NO_TRAINING: Final = "no_training"
FLOOR_EASY_RIDING: Final = "easy_riding"
FLOOR_BIKE_REST: Final = "bike_rest"
#: Batch 303: what follows a symptom. A hard session becomes an easy ride; Zone 2,
#: strength and mobility stay as planned; the day is at least Amber and never Red for it.
FLOOR_HARD_WORK_TO_EASY: Final = "hard_work_to_easy"

ACTION_AS_PLANNED: Final = "as_planned"
ACTION_HOLD_TARGETS: Final = "hold_targets"
ACTION_MOVE_OR_HOLD: Final = "move_or_hold"
ACTION_EASE_HARD: Final = "ease_hard"
ACTION_RECOVERY: Final = "recovery"
ACTION_SHORTENED_Z2: Final = "shortened_zone2"
ACTION_OFF_THE_BIKE: Final = "off_the_bike"
ACTION_NO_TRAINING: Final = "no_training"
#: Batch 306 (Craig, 3 Oct 2026): on a tired Amber (sleep or how he feels clearly off)
#: Mark picks how to ride a hard session, easy Zone 2 or tempo, at full length, and a
#: long ride is offered shorter in one tap. Neither changes anything until he picks:
#: the planned session stays on Zwift.
ACTION_PICK_ZONE2_OR_TEMPO: Final = "pick_zone2_or_tempo"
ACTION_OFFER_SHORTER: Final = "offer_shorter"
#: Batch 336 (CI330-03): a test is ridden as planned or moved to a fresher day, never
#: eased or picked: ridden eased or tired, it gives a false FTP for the next block.
ACTION_MOVE_TEST: Final = "move_test"
#: Batch 339 (HS332-05): while a chest or heart follow-up is open, loaded strength is
#: treated as hard work: gentle mobility instead until he has spoken to his GP or 111.
ACTION_MOBILITY_INSTEAD: Final = "mobility_instead"


@dataclass(frozen=True, slots=True)
class Threshold:
    """One line the engine uses, stated once (295.4)."""

    key: str
    value: float
    units: str
    source: str
    reason: str


def _threshold(key: str, value: float, units: str, source: str, reason: str) -> Threshold:
    return Threshold(key=key, value=value, units=units, source=source, reason=reason)


#: Every line the graded verdict uses. The replay report prints this table, the
#: provenance cites it, and the tests read it rather than repeating the numbers.
THRESHOLDS: Final[dict[str, Threshold]] = {
    item.key: item
    for item in (
        _threshold(
            "hrv_baseline_window_days",
            84,
            "days",
            "the acute HRV rail's window (Batch 246)",
            "His HRV normal is the nights before this morning over the same window the "
            "acute rail uses, so there is one definition of his normal. Replayed, 28, 56 "
            "and 84 days put much the same mornings below the smallest worthwhile "
            "change: the choice barely matters, and 84 is the most stable.",
        ),
        _threshold(
            "hrv_baseline_min_nights",
            21,
            "nights",
            "the acute HRV rail (Batch 246)",
            "Fewer nights than this and his normal is not yet known, so HRV rates nothing.",
        ),
        _threshold(
            "hrv_week_nights",
            7,
            "nights",
            "Plews 2013; Javaloyes 2019",
            "The HRV-guided trials judge a 7-day rolling mean, not a single night, "
            "because one night swings several ms around his normal.",
        ),
        _threshold(
            "hrv_implausibly_high_sd",
            3.0,
            "SD of nightly HRV above his normal",
            "HS332-06 (Batch 339); Peltola 2012 on ectopic beats inflating HRV",
            "A night this far above his normal is more often the watch or an irregular "
            "rhythm than recovery, so it is left out of his 7-day reading. No night of his had "
            "reached it when it was set.",
        ),
        _threshold(
            "hrv_week_min_nights",
            4,
            "nights",
            "engineering choice",
            "A week with fewer readings than this is too thin to call a trend.",
        ),
        _threshold(
            "hrv_swc_sd",
            0.5,
            "SD of nightly HRV",
            "the smallest worthwhile change in the HRV-guided trials (Plews 2013; Javaloyes 2019)",
            "A 7-day mean more than half a standard deviation under his normal is below it "
            "by more than a worthwhile amount: mild. A 7-night mean is itself uncertain by "
            "nearly as much, so a morning near the line "
            "could fall either side (ST363-06, Batch 367.4). Once it lasts, it is marked "
            "(the persistence line below).",
        ),
        _threshold(
            "hrv_week_marked_sd",
            1.0,
            "SD of nightly HRV",
            "set just past his worst observed value; no trial source; in-sample, to be "
            "re-derived once six months of his data exist (Batch 367.4)",
            "A week this far down is marked. It was set past the lowest 7-day mean of his "
            "first three months, and first fired on a holiday's low week. A week-long "
            "dip is usually marked by the persistence line first.",
        ),
        _threshold(
            "hrv_persistence_mornings",
            3,
            "mornings in a row",
            "Javaloyes 2019 and Vesterinen 2016 (a 7-day mean under the smallest "
            "worthwhile change made that day low-intensity); Kiviniemi 2007 (a 2-day fall "
            "did too); softened by the 1 Oct review",
            "A 7-day mean under his smallest worthwhile change on this many mornings in a "
            "row is marked: the dip has lasted. So is one under it with last night under "
            "his acute floor, where the week and the night agree. The trials eased the "
            "first such morning; he moves or holds for two, then eases (Batch 304).",
        ),
        _threshold(
            "hrv_catch_up_nights",
            2,
            "nights back in his range",
            "an engineering choice: one night swings several ms; it departs from the trials, "
            "which judge the same lagging 7-day mean, only in the 7 days after a holiday",
            "After a holiday the 7-day mean lags his nights. Once his last this-many nights "
            "are each at or above the line the reading uses (his normal, or recovery-week "
            "normal, minus the smallest worthwhile change), last night was at home and the "
            "week holds a night he slept away, a marked week counts as a little off, so a "
            "hard session is held at its targets rather than eased (Batch 310, Craig, 4 Oct "
            "2026). It never takes a little off to nothing, and one night under the line "
            "ends it.",
        ),
        _threshold(
            "hrv_recovery_min_nights",
            7,
            "nights",
            "Batch 275 (his HRV averages lower in recovery weeks)",
            "In a recovery or taper week his HRV is judged against earlier recovery and "
            "taper nights, so the expected dip is not read as strain. With fewer earlier "
            "recovery nights than this, his ordinary normal applies.",
        ),
        _threshold(
            "resting_hr_rise_mild_bpm",
            4,
            "bpm over his median",
            "his own spread: 4 is more than 2 SD",
            "One morning this far up is mild; so are two mornings above his usual range "
            "(the review, MD-3), which on its own is no longer a cap.",
        ),
        _threshold(
            "resting_hr_rise_marked_bpm",
            5,
            "bpm over his median",
            "about 3 SD for him",
            "Marked. 7 bpm or more stays the off-the-bike floor (Batch 293).",
        ),
        _threshold(
            "sleep_score_mild_below",
            74,
            "age-adjusted sleep score",
            "the app's Green line for sleep (Batch 61)",
            "A fair night is mild.",
        ),
        _threshold(
            "sleep_score_marked_below",
            60,
            "age-adjusted sleep score",
            "the app's Red line for sleep (Batch 61)",
            "A very poor night is marked, and on its own that is Amber, not Red: easy "
            "riding is fine after a poor night and helps rebuild sleep pressure "
            "(Batch 215; the review, CO-3).",
        ),
        _threshold(
            "sleep_duration_window_days",
            84,
            "days",
            "the app's personal-baseline window",
            "His usual total sleep is the nights before this morning over 84 days.",
        ),
        _threshold(
            "sleep_duration_min_nights",
            21,
            "nights",
            "the app's personal-baseline minimum",
            "Fewer nights than this and total sleep rates nothing.",
        ),
        _threshold(
            "sleep_duration_mild_sd",
            1.5,
            "SD of his total sleep",
            "set from the replay",
            "More than an hour under his usual: mild. Replayed, about one night in ten.",
        ),
        _threshold(
            "sleep_duration_marked_sd",
            2.5,
            "SD of his total sleep",
            "set from the replay",
            "About two hours under his usual: marked. Replayed, a few nights, most of them "
            "already very poor by the score.",
        ),
        _threshold(
            "acwr_mild",
            1.3,
            "acute:chronic load ratio",
            "the top of the balanced range the app already uses (Batch 201); the ratio "
            "comes from a team-sport injury model (Gabbett 2016) and is contested "
            "(Impellizzeri 2020), and Garmin calls up to 1.4 optimal",
            "Used only to replay mornings graded before Batch 316, where a ramp above the "
            "balanced range was mild. Since then the ratio counts only from 1.5, Garmin's "
            "'high' (acwr_marked): 1.3 to 1.5 is inside what Garmin calls optimal, and most "
            "mornings load alone made cautious were followed by a normal one (the 6 "
            "Oct review).",
        ),
        _threshold(
            "acwr_marked",
            1.5,
            "acute:chronic load ratio",
            "the app's load cap (Batch 167), where Garmin's 'high' starts; contested "
            "evidence, as above",
            "A fast ramp is marked, and on its own makes the day Amber. Since Batch 316 it is "
            "the ratio's only line: under it the ratio counts for nothing. Whether a ratio "
            "from 1.5 should be mild instead, holding the sessions it now eases, is left for "
            "Craig (Decision #445).",
        ),
        _threshold(
            "recovery_time_mild_hours",
            24,
            "hours",
            "Garmin's own estimate, no trial source; the line is the app's load cap (Batch 167)",
            "More than a day of Garmin recovery time left is mild, and counts only before a "
            "hard session (Batch 316): fine for an easy session or a rest day, a reason to "
            "move a hard one.",
        ),
        _threshold(
            "recovery_time_marked_hours",
            48,
            "hours",
            "set just past his worst observed value; Garmin's own estimate, no trial source",
            "More than two days left is marked, and counts on any day. It was set past his "
            "highest at wake, so this line has never fired; it is for an unusual "
            "debt.",
        ),
        _threshold(
            "yesterday_hard_mild",
            1,
            "hard day before a hard session",
            "engineering choice, no trial source; it overlaps Garmin's recovery time",
            "A hard day yesterday is mild only when today's session is hard too (Batch "
            "305). Before an easy day it is the recovery his plan set, not something off. "
            "Replayed on 3 Oct 2026, some of the mornings it made mild had an easy "
            "session, and those now count for nothing.",
        ),
        _threshold(
            "readiness_confirms_domains",
            1,
            "domain",
            "deliberate extra weight (Craig, 3 Oct 2026); readiness restates his sleep "
            "and recovery time, so it is not independent evidence",
            "Low readiness (Garmin's Low or Poor, or under his own lower quartile) turns "
            "this many mild sleep or load domains marked, sleep first, and never votes on "
            "its own. It counts that night twice on purpose; replayed on 3 Oct 2026 it "
            "decided the colour of only a few mornings.",
        ),
        _threshold(
            "feel_window_days",
            84,
            "days",
            "the app's personal-baseline window",
            "His usual feel is his morning check-ins over the 84 days before this one.",
        ),
        _threshold(
            "feel_min_check_ins",
            14,
            "check-ins",
            "engineering choice",
            "With fewer scored check-ins than this his spread is not yet known, and the "
            "fallback lines below apply.",
        ),
        _threshold(
            "feel_mild_sd",
            1.0,
            "SD of his feel",
            "the review (his feel tracks his physiology; Saw 2016)",
            "Feeling a standard deviation below his usual is mild.",
        ),
        _threshold(
            "feel_marked_sd",
            2.0,
            "SD of his feel",
            "the review",
            "Two standard deviations below is marked.",
        ),
        _threshold(
            "feel_rough_max",
            3,
            "feel score (0-10)",
            "the check-in's own word for 0-3 (Batch 146)",
            "Rough on its own makes the day Red: only his own taps may relax the day, and "
            "this one never relaxes it.",
        ),
        _threshold(
            "feel_fallback_mild_max",
            5,
            "feel score (0-10)",
            "his own lines on 28 Sep 2026",
            "Mild when his spread is not yet known.",
        ),
        _threshold(
            "feel_fallback_marked_max",
            4,
            "feel score (0-10)",
            "his own lines on 28 Sep 2026",
            "Marked when his spread is not yet known.",
        ),
        _threshold(
            "long_ride_minutes",
            120,
            "minutes",
            "his plan's long endurance rides (up to 150 minutes)",
            "A ride this long is a key session even at Zone 2.",
        ),
        _threshold(
            "holiday_return_min_nights",
            5,
            "nights",
            "Craig's option (a), 7 Dec 2026 (Batch 406)",
            "A holiday this long or longer eases his first mornings home: a week away costs "
            "fitness and sleep, and coming straight back to the full session asks too much.",
        ),
        _threshold(
            "holiday_return_mornings",
            3,
            "mornings",
            "Craig's option (a), 7 Dec 2026 (Batch 406)",
            "On this many mornings after the holiday's end date a hard ride is eased a zone "
            "at full length, whatever the colour.",
        ),
    )
}


def _t(key: str) -> float:
    return THRESHOLDS[key].value


@dataclass(frozen=True, slots=True)
class PlannedSession:
    """One live session today, classified for the session-aware actions."""

    id: str | None
    title: str | None
    workout_type: str | None
    planned_minutes: int | None
    is_bike: bool
    #: Anything above Zone 2 (the scaling rule's own endurance test).
    is_hard: bool
    has_vo2: bool
    #: VO2, threshold-type work or a long ride: the sessions under-training costs.
    is_key: bool
    #: Batch 336: an FTP test (the plan row's ``structuredWorkout.test``).
    is_test: bool = False


@dataclass(frozen=True, slots=True)
class GradingInputs:
    """Everything the engine reads, as plain values."""

    subject_date: date
    #: The morning's ``acutePhysiology`` packet: the floors, the HRV and resting-heart-rate
    #: rails and data sufficiency, computed once by ``morning_verdict.acute_physiology_rail``.
    acute: Mapping[str, Any]
    #: Nightly overnight HRV since readings became reliable, up to and including last
    #: night, as ``(date, ms)``.
    hrv_nights: tuple[tuple[date, float], ...] = ()
    #: Nights inside a recovery or taper block (Batch 275's grouping).
    recovery_week_nights: frozenset[date] = frozenset()
    #: Is this morning inside a recovery or taper block? (his recovery-week HRV normal)
    in_recovery_week: bool = False
    #: Is this morning inside a recovery, taper or consolidation block? (actions hold)
    recovery_class_block: bool = False
    #: Batch 298: that block's kind as his plan names it ("consolidation", "taper",
    #: "recovery" or "rest"), so the words name the week he is in. ``None`` outside one.
    light_week: str | None = None
    sleep_score_raw: int | None = None
    sleep_score_age_adjusted: int | None = None
    sleep_minutes: float | None = None
    #: Total sleep in minutes on the nights before this morning, inside the window.
    sleep_minutes_history: tuple[float, ...] = ()
    acwr: float | None = None
    recovery_time_min: float | None = None
    yesterday_load: str | None = None
    feel: int | None = None
    #: His morning feel scores before this morning, inside the window.
    feel_history: tuple[int, ...] = ()
    readiness_level: str | None = None
    readiness_score: float | None = None
    readiness_lower_quartile: float | None = None
    sessions: tuple[PlannedSession, ...] = ()
    rest_day: bool = False
    #: Batch 297: his check-in note says he feels unwell or unusually tired, so the
    #: subjective domain is one notch worse than his feel alone. Never negative.
    notes_feel_notch: int = 0
    notes_feel_words: str | None = None
    #: Batch 304: a 7-day HRV dip that has lasted rates autonomic marked. A graded
    #: morning stored before the rule is replayed without it, so the replay gives back
    #: exactly what Mark saw (``references.hrvPersistence``).
    hrv_persistence: bool = True
    #: Batch 305: a hard day yesterday counts only when today's session is hard. A
    #: graded morning stored before the rule is replayed without it
    #: (``references.yesterdayCountsOnHardDays``).
    yesterday_counts_on_hard_days: bool = True
    #: Batch 306: a tired Amber offers Mark his choices. A graded morning stored before
    #: it is replayed without them (``references.tiredMorningChoices``).
    tired_morning_choices: bool = True
    #: Batch 310: after a holiday, a 7-day dip still catching up once his nights are back
    #: is a little off. A graded morning stored before the rule is replayed without it
    #: (``references.hrvHolidayCatchUp``).
    hrv_holiday_catch_up: bool = True
    #: Batch 316: the load ratio counts only from Garmin's high (1.5), and a day of
    #: Garmin recovery time only before a hard session. A graded morning stored before
    #: the rules is replayed without them (``references.loadRatioFromHigh`` and
    #: ``references.recoveryTimeCountsOnHardDays``).
    load_ratio_from_high: bool = True
    recovery_time_counts_on_hard_days: bool = True
    #: Batch 311 (b): the catch-up reaches any 7-day dip, holiday or not, once his last
    #: two nights are back. A graded morning stored before it is replayed without it
    #: (``references.hrvCatchUpAnyDip``).
    hrv_catch_up_any_dip: bool = True
    #: Batch 336: a test is ridden as planned or moved, never eased, picked or held. A
    #: graded morning stored before the rule is replayed without it
    #: (``references.testMovedNotEased``).
    test_moved_not_eased: bool = True
    #: Batch 311: Garmin's own HRV status is below Balanced (Low or Poor, or Unbalanced
    #: with its 7-day average under its own baseline), so its readiness carries the dip.
    garmin_hrv_below_balanced: bool = False
    #: Batch 311's readiness candidates, which failed the replay's guard; Craig kept
    #: them off on 28 Oct (Decision #446). Off in production; the replay can force each
    #: on (``--rule-effect``) to list what it changes. (a) readiness cannot confirm a fair
    #: night while Garmin's HRV status is below Balanced; (c) readiness confirms a mild
    #: load domain only; (d) readiness never confirms.
    readiness_skips_fair_night_on_low_hrv: bool = False
    readiness_confirms_load_only: bool = False
    #: Batch 311 (e), replayed on 28 Oct (Decision #446): his HRV normal, for the acute
    #: rail and the 7-day rating, leaves out the 7 nights the morning judges and every
    #: night he slept away. Off in production, and turning it on is Craig's decision;
    #: the replay can force it on.
    hrv_normal_leaves_out_judged_week: bool = False
    #: The nights of his HRV history he slept away, dated as his readings are, for (e).
    hrv_history_nights_away: frozenset[date] = frozenset()
    readiness_never_confirms: bool = False
    #: Batch 415: Garmin's own 7-day average this morning, for the words only (``_against``):
    #: no rating reads it.
    garmin_hrv_weekly_ms: float | None = None
    #: Batch 310: the nights inside this morning's 7-night week that he slept away, each
    #: dated by the morning after it (:func:`week_nights_away`). Stored with the morning
    #: (``references.hrvWeekNightsAway``), so the replay sees what the morning saw.
    hrv_nights_away: frozenset[date] = frozenset()
    #: Batch 406: which of his first mornings home after a holiday of five or more nights
    #: this is (:func:`holiday_return_day`), or ``None``. Stored with the morning
    #: (``references.holidayReturnDay``), so the replay sees what the morning saw.
    holiday_return_day: int | None = None
    #: Batch 406 (Craig's option a, 7 Dec 2026): on those mornings a hard ride is eased a
    #: zone at full length, whatever the colour. A graded morning stored before the rule is
    #: replayed without it (``references.easedReturn``).
    eased_return: bool = True


@dataclass(frozen=True, slots=True)
class SignalReading:
    domain: str
    signal: str
    rating: Rating
    value: float | None
    reference: str | None
    reason: str
    #: His usual for this signal (his HRV normal, his resting-HR median), for the
    #: Mark-facing phrase. ``None`` where the phrase needs no comparison.
    usual: float | None = None
    #: Batch 304: mornings in a row his 7-day HRV has been under his smallest worthwhile
    #: change, on the persistent readings only.
    streak: int | None = None
    #: Batch 317: a 7-day reading judged against his recovery-week usual, which is not
    #: the usual every other line quotes, so its words say which usual it is.
    recovery_week: bool = False
    #: Batch 389: Garmin's own sleep score, on an age-adjusted reading that differs from
    #: it, so the words can say which score the number is. ``None`` when the reading is
    #: Garmin's own number (no age credit, or the raw-score pass). Not in the packet: the
    #: reason line names the score.
    garmin_score: float | None = None
    #: Batch 415: Garmin's own 7-day average, on a 7-day reading, for the words only. The
    #: engine judges its own mean of the nights, which can round a point away from the
    #: figure Garmin and the metrics list show him. Not in the packet.
    garmin_week_ms: float | None = None

    def to_packet(self) -> dict[str, Any]:
        packet: dict[str, Any] = {
            "domain": self.domain,
            "signal": self.signal,
            "rating": self.rating,
            "value": self.value,
            "reference": self.reference,
            "reason": self.reason,
        }
        if self.streak is not None:
            packet["streak"] = self.streak
        return packet


@dataclass(frozen=True, slots=True)
class DomainRating:
    domain: str
    rating: Rating
    signals: tuple[SignalReading, ...] = ()
    confirmed_by_readiness: bool = False

    def to_packet(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "rating": self.rating,
            "confirmedByReadiness": self.confirmed_by_readiness,
            "signals": [signal.to_packet() for signal in self.signals if signal.rating != "none"],
        }


@dataclass(frozen=True, slots=True)
class SessionAction:
    session_id: str | None
    title: str | None
    workout_type: str | None
    is_key: bool
    is_hard: bool
    action: str
    detail: str

    def to_packet(self) -> dict[str, Any]:
        return {
            "plannedWorkoutId": self.session_id,
            "title": self.title,
            "workoutType": self.workout_type,
            "isKey": self.is_key,
            "isHard": self.is_hard,
            "action": self.action,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class GradedVerdict:
    status: str
    #: Green with the targets held: exactly one domain is mild.
    held: bool
    domains: tuple[DomainRating, ...]
    floor: str | None
    reasons: tuple[str, ...]
    rough_check_in: bool = False
    age_credit_guard_applied: bool = False
    missing_data_floor_applied: bool = False
    actions: tuple[SessionAction, ...] = field(default_factory=tuple)
    #: The Mark-facing line saying why today is this colour (Batch 296).
    summary: str = ""
    #: Batch 303: why the hard-work-to-easy floor applies (``fever_return`` or
    #: ``chest_question``), and its Mark-facing reason. ``None`` when it does not.
    easing: str | None = None
    easing_reason: str | None = None
    #: What the stored rows cannot give back later: the replay reads these from a
    #: graded packet so it reproduces production exactly (Batch 296).
    references: Mapping[str, Any] = field(default_factory=dict)

    def domain(self, name: str) -> DomainRating:
        return next(item for item in self.domains if item.domain == name)

    @property
    def label(self) -> str:
        return "Green (held)" if self.held else self.status

    def to_packet(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "held": self.held,
            "floor": self.floor,
            "easing": self.easing,
            "roughCheckIn": self.rough_check_in,
            "ageCreditGuardApplied": self.age_credit_guard_applied,
            "missingDataFloorApplied": self.missing_data_floor_applied,
            "domains": [item.to_packet() for item in self.domains],
            "reasons": list(self.reasons),
            "summary": self.summary,
            "actions": [item.to_packet() for item in self.actions],
            "references": dict(self.references),
        }


# -- signals -----------------------------------------------------------------------------


def _worst(ratings: Iterable[Rating]) -> Rating:
    return max(ratings, key=lambda rating: RATING_ORDER[rating], default="none")


def _reading(
    domain: str,
    signal: str,
    rating: Rating,
    value: float | None,
    reason: str,
    reference: str | None = None,
    usual: float | None = None,
    streak: int | None = None,
    recovery_week: bool = False,
) -> SignalReading:
    return SignalReading(
        domain=domain,
        signal=signal,
        rating=rating,
        value=round(value, 2) if value is not None else None,
        reference=reference,
        reason=reason,
        usual=round(usual, 2) if usual is not None else None,
        streak=streak,
        recovery_week=recovery_week,
    )


def _mean_sd(values: Sequence[float]) -> tuple[float, float]:
    """Mean and population SD in plain floats (``statistics`` is exact, and slow)."""

    count = len(values)
    centre = sum(values) / count
    return centre, (sum((value - centre) ** 2 for value in values) / count) ** 0.5


def _n(value: Any) -> str:
    """A reading as Mark's devices show it: whole numbers without a trailing .0."""

    number = _as_float(value)
    if number is None:
        return "unknown"
    return str(int(number)) if number.is_integer() else f"{number:.1f}"


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, slots=True)
class _HrvWeek:
    """One morning's 7-day HRV against his normal, as that morning would rate it."""

    rating: Rating
    #: The 7-day mean; ``None`` when no night falls in the week.
    week_mean: float | None
    #: His normal; ``None`` when there are too few nights to judge the week.
    centre: float | None = None
    spread: float = 0.0
    basis: str = "his usual"

    @property
    def recovery_week(self) -> bool:
        return self.basis == _BASIS_RECOVERY_WEEK


_BASIS_USUAL: Final = "his usual"
_BASIS_RECOVERY_WEEK: Final = "his recovery-week usual"


def _hrv_usual(rail: Mapping[str, Any]) -> float | None:
    """His usual HRV as the rail publishes it (Batch 317, Decision #450).

    The mean of the nights the rail's floor uses: the one usual every Mark-facing line
    quotes. A rail stored before it carries only its median, which a regrade quotes.
    """

    usual = _as_float(rail.get("usualMs"))
    return usual if usual is not None else _as_float(rail.get("baselineMedianMs"))


def _hrv_week_on(inputs: GradingInputs, day: date, *, in_recovery_week: bool) -> _HrvWeek:
    """The 7-day rating for the morning of ``day`` (295.3), from the nights up to it."""

    week_start = day - timedelta(days=int(_t("hrv_week_nights")) - 1)
    week = [value for night, value in inputs.hrv_nights if week_start <= night <= day]
    window_start = day - timedelta(days=int(_t("hrv_baseline_window_days")))
    baseline = [value for night, value in inputs.hrv_nights if window_start <= night < day]
    # Batch 311 (e), off in production: the normal leaves out the week it judges and
    # the nights he slept away, while enough nights remain to judge the week by.
    if inputs.hrv_normal_leaves_out_judged_week:
        kept = [
            value
            for night, value in inputs.hrv_nights
            if window_start <= night < week_start and night not in inputs.hrv_history_nights_away
        ]
        if len(kept) >= _t("hrv_baseline_min_nights"):
            baseline = kept
    if len(week) < _t("hrv_week_min_nights") or len(baseline) < _t("hrv_baseline_min_nights"):
        return _HrvWeek("none", sum(week) / len(week) if week else None)
    centre, spread = _mean_sd(baseline)
    # Batch 339 (HS332-06): a night far above his normal is not recovery, and is left
    # out of the week so it cannot hide a dip.
    if spread > 0:
        high = centre + _t("hrv_implausibly_high_sd") * spread
        week = [value for value in week if value <= high]
    if len(week) < _t("hrv_week_min_nights"):
        return _HrvWeek("none", sum(week) / len(week) if week else None)
    basis = _BASIS_USUAL
    if in_recovery_week:
        recovery = [
            value
            for night, value in inputs.hrv_nights
            if night < week_start and night in inputs.recovery_week_nights
        ]
        if len(recovery) >= _t("hrv_recovery_min_nights"):
            centre = sum(recovery) / len(recovery)
            basis = _BASIS_RECOVERY_WEEK
    week_mean = sum(week) / len(week)
    rating: Rating
    if week_mean < centre - _t("hrv_week_marked_sd") * spread:
        rating = "marked"
    elif week_mean < centre - _t("hrv_swc_sd") * spread:
        rating = "mild"
    else:
        rating = "none"
    return _HrvWeek(rating, week_mean, centre, spread, basis)


def _hrv_streak(inputs: GradingInputs) -> int:
    """Mornings in a row, to this one, his 7-day HRV has been under his SWC (Batch 304).

    Each earlier morning is rated as it would have been that morning: its own week, its
    own normal and its own recovery-week basis. The count stops at the first morning
    that was within his range or had too few nights to judge.
    """

    streak = 0
    day = inputs.subject_date
    while True:
        in_recovery = (
            inputs.in_recovery_week
            if day == inputs.subject_date
            else day in inputs.recovery_week_nights
        )
        if _hrv_week_on(inputs, day, in_recovery_week=in_recovery).rating == "none":
            return streak
        streak += 1
        day -= timedelta(days=1)


def _hrv_persistent(
    inputs: GradingInputs, *, week_mean: float, centre: float, basis: str, reference: str
) -> SignalReading | None:
    """A 7-day dip that has lasted, or that last night agrees with, is marked (Batch 304).

    The trials the engine cites made a 7-day mean under the smallest worthwhile change a
    low-intensity day at once (Javaloyes 2019, Vesterinen 2016), and a 2-day fall too
    (Kiviniemi 2007). The 1 Oct review softened that to three mornings in a row, or one
    with last night under his acute floor, which keeps it within his "at worst Amber".
    """

    streak = _hrv_streak(inputs)
    if streak >= _t("hrv_persistence_mornings"):
        return _reading(
            DOMAIN_AUTONOMIC,
            "hrv_7_day_persistent",
            "marked",
            week_mean,
            f"7-day HRV {week_mean:.1f} ms has been under {basis} {centre:.1f} ms by more than "
            f"the smallest worthwhile change for {streak} mornings in a row.",
            reference,
            usual=centre,
            streak=streak,
            recovery_week=basis == _BASIS_RECOVERY_WEEK,
        )
    rail = _mapping(inputs.acute.get("overnightHrv"))
    if rail.get("triggered") is True:
        current = _as_float(rail.get("currentMs"))
        return _reading(
            DOMAIN_AUTONOMIC,
            "hrv_7_day_low_night",
            "marked",
            current,
            f"7-day HRV {week_mean:.1f} ms is under {basis} {centre:.1f} ms by more than the "
            f"smallest worthwhile change, and last night's {_n(current)} ms is under his acute "
            f"floor of {_n(rail.get('acuteFloorMs'))} ms.",
            f"his median {_n(rail.get('baselineMedianMs'))} ms",
            usual=_hrv_usual(rail),
            streak=streak,
        )
    return None


def _hrv_catching_up(
    inputs: GradingInputs, week: _HrvWeek, reading: SignalReading
) -> SignalReading | None:
    """A 7-day dip still catching up with his nights is mild (Batches 310 and 311).

    The 7-day mean lags his nights: back from a holiday with his nights normal again,
    it stays under his line for days. Craig's rule of 4 Oct 2026: when the seven nights
    it averages include a night he slept away, last night was at home, and his last two
    nights are each at or above the line this reading uses (his normal, or recovery-week
    normal, minus the smallest worthwhile change), a marked week counts as a little off.
    It applies whichever line marked the week, and a mild week takes the same words. It
    never takes mild to none, and it leaves the 7-day rating alone, so 304's streak still
    counts these mornings and one night under the line marks the week again.

    Batch 311 (b) reaches any dip the same way, holiday or not: the trials the engine
    cites say ease once his nights are back, and the mean carries the same lag. Without a
    holiday it takes the signed-off words of a mild week, so Mark reads nothing new.
    """

    if reading.rating == "none":
        return None
    # 304's low-night clause has last night under his acute floor, under this line, so
    # it can never meet the rule; it is excluded here so that holds in every basis.
    if reading.signal == "hrv_7_day_low_night":
        return None
    if week.centre is None or week.week_mean is None:
        return None
    day = inputs.subject_date
    week_start = day - timedelta(days=int(_t("hrv_week_nights")) - 1)
    averaged = [night for night, _ in inputs.hrv_nights if week_start <= night <= day]
    holiday = any(night in inputs.hrv_nights_away for night in averaged)
    if day in inputs.hrv_nights_away:
        return None
    if not (inputs.hrv_holiday_catch_up if holiday else inputs.hrv_catch_up_any_dip):
        return None
    line = week.centre - _t("hrv_swc_sd") * week.spread
    by_night = dict(inputs.hrv_nights)
    recent = [
        by_night.get(day - timedelta(days=offset))
        for offset in range(int(_t("hrv_catch_up_nights")))
    ]
    # Missing data never makes the day better: a night without a reading is not back.
    if any(value is None or value < line for value in recent):
        return None
    nights = " and ".join(_n(value) for value in reversed(recent))
    if not holiday:
        return _reading(
            DOMAIN_AUTONOMIC,
            "hrv_7_day_catching_up_dip",
            "mild",
            week.week_mean,
            f"7-day HRV {week.week_mean:.1f} ms is still under {week.basis} "
            f"{week.centre:.1f} ms, but his last two nights ({nights} ms) are back at or "
            f"above {line:.1f} ms: the average is catching up, so it counts as a little off.",
            f"{week.basis} {week.centre:.1f} ms, SD {week.spread:.1f} ms",
            usual=week.centre,
            recovery_week=week.recovery_week,
        )
    return _reading(
        DOMAIN_AUTONOMIC,
        "hrv_7_day_catching_up",
        "mild",
        week.week_mean,
        f"7-day HRV {week.week_mean:.1f} ms is still under {week.basis} {week.centre:.1f} ms "
        f"after his holiday, but his last two nights ({nights} ms) are back at or above "
        f"{line:.1f} ms: the average is catching up, so it counts as a little off.",
        f"{week.basis} {week.centre:.1f} ms, SD {week.spread:.1f} ms",
        usual=week.centre,
        recovery_week=week.recovery_week,
    )


def _hrv_week(inputs: GradingInputs) -> SignalReading:
    """His 7-day mean HRV against his own normal (295.3), marked once it lasts (304).

    After a holiday, a dip still catching up with his nights is a little off (310).
    """

    week = _hrv_week_on(inputs, inputs.subject_date, in_recovery_week=inputs.in_recovery_week)
    reading = _hrv_week_reading(inputs, week)
    return replace(
        _hrv_catching_up(inputs, week, reading) or reading,
        garmin_week_ms=inputs.garmin_hrv_weekly_ms,
    )


def _hrv_week_reading(inputs: GradingInputs, week: _HrvWeek) -> SignalReading:
    if week.centre is None or week.week_mean is None:
        return _reading(
            DOMAIN_AUTONOMIC,
            "hrv_7_day",
            "none",
            week.week_mean,
            "Not enough nights yet to judge his week against his normal.",
        )
    centre, week_mean, basis = week.centre, week.week_mean, week.basis
    swc = _t("hrv_swc_sd") * week.spread
    reference = f"{basis} {centre:.1f} ms, SD {week.spread:.1f} ms"
    if week.rating == "marked":
        reason = (
            f"7-day HRV {week_mean:.1f} ms is more than {_t('hrv_week_marked_sd'):g} SD under "
            f"{basis} {centre:.1f} ms."
        )
    elif week.rating == "mild":
        if inputs.hrv_persistence:
            persistent = _hrv_persistent(
                inputs, week_mean=week_mean, centre=centre, basis=basis, reference=reference
            )
            if persistent is not None:
                return persistent
        reason = (
            f"7-day HRV {week_mean:.1f} ms is under {basis} {centre:.1f} ms by more than the "
            f"smallest worthwhile change ({swc:.1f} ms)."
        )
    else:
        reason = f"7-day HRV {week_mean:.1f} ms is within {basis} range."
    return _reading(
        DOMAIN_AUTONOMIC,
        "hrv_7_day",
        week.rating,
        week_mean,
        reason,
        reference,
        usual=centre,
        recovery_week=week.recovery_week,
    )


#: Batch 424: in the stored references, how many mornings in a row, to this one, his 7-day HRV
#: has been under his usual, whichever reading the call took from it.
HRV_LOW_MORNINGS: Final = "hrvLowMornings"

#: Batch 321.2: the reason lines for a reading missing inside a row that did arrive.
MISSING_HRV_REASON: Final = "No overnight HRV reading last night: it counts neither way today."
MISSING_SLEEP_SCORE_REASON: Final = "No sleep score last night: it counts neither way today."


def _missing_readings(inputs: GradingInputs) -> list[str]:
    """Readings missing from rows that arrived, which therefore rate as nothing."""

    lines: list[str] = []
    rail = _mapping(inputs.acute.get("overnightHrv"))
    if rail and rail.get("currentMs") is None:
        lines.append(MISSING_HRV_REASON)
    if inputs.sleep_score_age_adjusted is None:
        lines.append(MISSING_SLEEP_SCORE_REASON)
    return lines


def _hrv_overnight(acute: Mapping[str, Any]) -> SignalReading:
    """Last night's reading, through the acute rail's own arithmetic (Batch 294)."""

    rail = _mapping(acute.get("overnightHrv"))
    current = _as_float(rail.get("currentMs"))
    floor = _as_float(rail.get("acuteFloorMs"))
    if rail.get("illnessGrade") is True:
        return _reading(
            DOMAIN_AUTONOMIC,
            "hrv_overnight",
            "marked",
            current,
            f"Last night's HRV {_n(current)} ms is an illness-grade drop "
            f"(at or under {_n(rail.get('illnessLineMs'))} ms).",
            f"his median {_n(rail.get('baselineMedianMs'))} ms",
            usual=_hrv_usual(rail),
        )
    if rail.get("triggered") is True:
        # One low night is noise more often than not: at 1.5 SD it fired on 6 of 75
        # mornings, three by under 1 ms. It counts, but only as mild; the week decides.
        return _reading(
            DOMAIN_AUTONOMIC,
            "hrv_overnight",
            "mild",
            current,
            f"Last night's HRV {_n(current)} ms is under his acute floor of {_n(floor)} ms.",
            f"his median {_n(rail.get('baselineMedianMs'))} ms",
            usual=_hrv_usual(rail),
        )
    return _reading(
        DOMAIN_AUTONOMIC, "hrv_overnight", "none", current, "Last night's HRV is not low."
    )


def _resting_hr(acute: Mapping[str, Any]) -> SignalReading:
    rail = _mapping(acute.get("restingHeartRate"))
    current = _as_float(rail.get("currentBpm"))
    delta = _as_float(rail.get("deltaFromMedianBpm"))
    median_bpm = rail.get("baselineMedianBpm")
    usual = _as_float(median_bpm)
    reference = f"his median {_n(median_bpm)} bpm" if median_bpm is not None else None
    if rail.get("trigger") == "absolute_delta" or (
        delta is not None and delta >= _t("resting_hr_rise_marked_bpm")
    ):
        return _reading(
            DOMAIN_AUTONOMIC,
            "resting_hr",
            "marked",
            current,
            f"Resting heart rate {_n(current)} bpm is {_n(delta)} bpm over his median.",
            reference,
            usual=usual,
        )
    if rail.get("trigger") == "consecutive_q3":
        return _reading(
            DOMAIN_AUTONOMIC,
            "resting_hr_two_mornings",
            "mild",
            current,
            f"Resting heart rate {_n(current)} bpm has been above his usual range two mornings.",
            reference,
            usual=usual,
        )
    if delta is not None and delta >= _t("resting_hr_rise_mild_bpm"):
        return _reading(
            DOMAIN_AUTONOMIC,
            "resting_hr",
            "mild",
            current,
            f"Resting heart rate {_n(current)} bpm is {_n(delta)} bpm over his median.",
            reference,
            usual=usual,
        )
    return _reading(DOMAIN_AUTONOMIC, "resting_hr", "none", current, "Resting heart rate is usual.")


def _sleep_score(
    score: int | None, *, signal: str, garmin_score: int | None = None
) -> SignalReading:
    """The sleep score reading, rated on ``score``.

    Batch 389: ``garmin_score`` is Garmin's own score when ``score`` is the age-adjusted
    one. When the two differ, the reading says it is the age-adjusted score and carries
    Garmin's beside it; Home's line used to give one score for a night while Garmin, the
    brief and the metrics table gave another. The rating is
    unchanged: it is always on ``score``.
    """

    if score is None:
        return _reading(DOMAIN_SLEEP, signal, "none", None, "No sleep score.")
    adjusted = garmin_score is not None and garmin_score != score
    name = "Age-adjusted sleep score" if adjusted else "Sleep score"
    if score < _t("sleep_score_marked_below"):
        rating: Rating = "marked"
        quality = "very poor"
    elif score < _t("sleep_score_mild_below"):
        rating, quality = "mild", "fair"
    else:
        rating, quality = "none", "good"
    reading = _reading(DOMAIN_SLEEP, signal, rating, score, f"{name} {score} is {quality}.")
    if garmin_score is None or not adjusted:
        return reading
    return replace(reading, garmin_score=float(garmin_score))


def _sleep_duration(inputs: GradingInputs) -> SignalReading:
    minutes = inputs.sleep_minutes
    history = inputs.sleep_minutes_history
    if minutes is None or len(history) < _t("sleep_duration_min_nights"):
        return _reading(DOMAIN_SLEEP, "total_sleep", "none", minutes, "Total sleep not judged.")
    centre, spread = _mean_sd(history)
    reference = f"his usual {centre / 60:.1f} h, SD {spread / 60:.2f} h"
    if spread and minutes < centre - _t("sleep_duration_marked_sd") * spread:
        rating: Rating = "marked"
    elif spread and minutes < centre - _t("sleep_duration_mild_sd") * spread:
        rating = "mild"
    else:
        rating = "none"
    return _reading(
        DOMAIN_SLEEP,
        "total_sleep",
        rating,
        minutes,
        f"Total sleep {minutes / 60:.1f} h against his usual {centre / 60:.1f} h.",
        reference,
    )


def _load(inputs: GradingInputs) -> tuple[SignalReading, ...]:
    readings: list[SignalReading] = []
    acwr = inputs.acwr
    if acwr is not None and acwr >= _t("acwr_marked"):
        readings.append(_reading(DOMAIN_LOAD, "acwr", "marked", acwr, f"Load ratio {acwr:.2f}."))
    elif acwr is not None and acwr >= _t("acwr_mild") and not inputs.load_ratio_from_high:
        readings.append(_reading(DOMAIN_LOAD, "acwr", "mild", acwr, f"Load ratio {acwr:.2f}."))
    elif acwr is not None and acwr >= _t("acwr_mild"):
        # Batch 316: inside what Garmin calls optimal, so it counts for nothing.
        readings.append(
            _reading(
                DOMAIN_LOAD,
                "acwr",
                "none",
                acwr,
                f"Load ratio {acwr:.2f}, under the {_t('acwr_marked'):.1f} Garmin calls high.",
            )
        )
    else:
        readings.append(_reading(DOMAIN_LOAD, "acwr", "none", acwr, "Load ratio is balanced."))
    hours = inputs.recovery_time_min / 60 if inputs.recovery_time_min is not None else None
    if hours is not None and hours > _t("recovery_time_marked_hours"):
        readings.append(
            _reading(DOMAIN_LOAD, "recovery_time", "marked", hours, f"{hours:.0f} h recovery left.")
        )
    elif (
        hours is not None
        and hours > _t("recovery_time_mild_hours")
        and inputs.recovery_time_counts_on_hard_days
        and not _hard_ride_today(inputs)
    ):
        # Batch 316: a day of recovery left is fine for an easy session or a rest day.
        readings.append(
            _reading(
                DOMAIN_LOAD,
                "recovery_time",
                "none",
                hours,
                f"{hours:.0f} h recovery left, and today's session is easy: a day of recovery "
                "is fine for an easy session, so it does not count against today.",
            )
        )
    elif hours is not None and hours > _t("recovery_time_mild_hours"):
        readings.append(
            _reading(DOMAIN_LOAD, "recovery_time", "mild", hours, f"{hours:.0f} h recovery left.")
        )
    else:
        readings.append(_reading(DOMAIN_LOAD, "recovery_time", "none", hours, "Recovered."))
    readings.append(_yesterday_load(inputs))
    return tuple(readings)


def _yesterday_load(inputs: GradingInputs) -> SignalReading:
    """A hard day yesterday, which counts only before a hard session (Batch 305)."""

    if (inputs.yesterday_load or "").lower() != "hard":
        return _reading(DOMAIN_LOAD, "yesterday_load", "none", None, "Yesterday was not hard.")
    if inputs.yesterday_counts_on_hard_days and not _hard_ride_today(inputs):
        return _reading(
            DOMAIN_LOAD,
            "yesterday_load",
            "none",
            None,
            "Yesterday's training was hard, and today's session is easy: that is the "
            "recovery his plan set, so it does not count against today.",
        )
    return _reading(
        DOMAIN_LOAD,
        "yesterday_load",
        "mild",
        None,
        "Yesterday's training was hard, and he is still recovering from it.",
    )


def _feel(inputs: GradingInputs) -> SignalReading:
    feel = inputs.feel
    if feel is None:
        return _reading(DOMAIN_SUBJECTIVE, "feel", "none", None, "No check-in feel.")
    history = [float(score) for score in inputs.feel_history]
    centre, spread = _mean_sd(history) if history else (0.0, 0.0)
    if len(history) >= _t("feel_min_check_ins") and spread > 0:
        reference = f"his usual {centre:.1f}, SD {spread:.1f}"
        if feel <= centre - _t("feel_marked_sd") * spread:
            rating: Rating = "marked"
        elif feel <= centre - _t("feel_mild_sd") * spread:
            rating = "mild"
        else:
            rating = "none"
    else:
        reference = "fallback lines"
        if feel <= _t("feel_fallback_marked_max"):
            rating = "marked"
        elif feel <= _t("feel_fallback_mild_max"):
            rating = "mild"
        else:
            rating = "none"
    return _reading(DOMAIN_SUBJECTIVE, "feel", rating, feel, f"He said {feel}.", reference)


_NOTCH_UP: Final[dict[str, Rating]] = {"none": "mild", "mild": "marked", "marked": "marked"}


def _notes_feel(inputs: GradingInputs, feel_rating: Rating) -> SignalReading:
    """His note, one notch worse than his feel alone, and never better (Batch 297)."""

    if inputs.notes_feel_notch <= 0:
        return _reading(DOMAIN_SUBJECTIVE, "notes_feel", "none", None, "No note of feeling worse.")
    words = inputs.notes_feel_words or "he feels unwell or unusually tired"
    return _reading(
        DOMAIN_SUBJECTIVE,
        "notes_feel",
        _NOTCH_UP[feel_rating],
        None,
        f'His note: "{words}".',
        "one notch worse than his feel alone",
    )


def _readiness_low(inputs: GradingInputs) -> bool:
    level = (inputs.readiness_level or "").lower()
    if level in {"low", "poor"}:
        return True
    return (
        inputs.readiness_score is not None
        and inputs.readiness_lower_quartile is not None
        and inputs.readiness_score < inputs.readiness_lower_quartile
    )


def _signals(inputs: GradingInputs) -> dict[str, tuple[SignalReading, ...]]:
    """Every signal except the sleep score, which is rated twice (see ``grade``)."""

    return {
        DOMAIN_AUTONOMIC: (
            _hrv_overnight(inputs.acute),
            _hrv_week(inputs),
            _resting_hr(inputs.acute),
        ),
        DOMAIN_SLEEP: (_sleep_duration(inputs),),
        DOMAIN_LOAD: _load(inputs),
        DOMAIN_SUBJECTIVE: (feel := _feel(inputs), _notes_feel(inputs, feel.rating)),
    }


def _readiness_confirmable(inputs: GradingInputs) -> tuple[str, ...]:
    """The mild domains low readiness may confirm, in order (Batch 305; 311's candidates)."""

    if inputs.readiness_never_confirms:
        return ()
    if inputs.readiness_confirms_load_only:
        return (DOMAIN_LOAD,)
    if inputs.readiness_skips_fair_night_on_low_hrv and inputs.garmin_hrv_below_balanced:
        return (DOMAIN_LOAD,)
    return (DOMAIN_SLEEP, DOMAIN_LOAD)


def _domains(
    signals: Mapping[str, tuple[SignalReading, ...]],
    *,
    sleep_score: int | None,
    readiness_low: bool,
    confirmable: tuple[str, ...] = (DOMAIN_SLEEP, DOMAIN_LOAD),
    garmin_sleep_score: int | None = None,
) -> tuple[DomainRating, ...]:
    # Batch 389: ``garmin_sleep_score`` is given only when ``sleep_score`` is the
    # age-adjusted score, so its reading can say which score it is.
    sleep_reading = _sleep_score(sleep_score, signal="sleep_score", garmin_score=garmin_sleep_score)
    by_domain = {
        **signals,
        DOMAIN_SLEEP: (sleep_reading, *signals[DOMAIN_SLEEP]),
    }
    ratings: dict[str, Rating] = {
        name: _worst(signal.rating for signal in by_domain[name]) for name in DOMAINS
    }
    confirmed: tuple[str, ...] = ()
    # Readiness never votes on its own; it confirms a mild domain it restates (sleep
    # first, then load). Because it restates them, a confirmed domain counts the same
    # night twice: deliberate extra weight, limited by the table (Batch 305).
    if readiness_low:
        confirmed = tuple(name for name in confirmable if ratings[name] == "mild")[
            : int(_t("readiness_confirms_domains"))
        ]
        for name in confirmed:
            ratings[name] = "marked"
    return tuple(
        DomainRating(
            domain=name,
            rating=ratings[name],
            signals=by_domain[name],
            confirmed_by_readiness=name in confirmed,
        )
        for name in DOMAINS
    )


def _combine(domains: Sequence[DomainRating], *, rough: bool) -> tuple[str, bool]:
    marked = sum(1 for item in domains if item.rating == "marked")
    mild = sum(1 for item in domains if item.rating == "mild")
    if rough or marked >= 2:
        return "Red", False
    if marked == 1 or mild >= 2:
        return "Amber", False
    return "Green", mild == 1


_STATUS_ORDER: Final[dict[str, int]] = {"Green": 0, "Amber": 1, "Red": 2}


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _floors(acute: Mapping[str, Any]) -> tuple[str | None, bool]:
    """``(symptom floor, bike rest)`` from the acute rail (Batch 294)."""

    symptoms = _mapping(acute.get("symptoms"))
    if acute.get("requiresTrainingRest") is True:
        symptom_floor: str | None = FLOOR_NO_TRAINING
    elif symptoms.get("triggered") is True:
        symptom_floor = FLOOR_EASY_RIDING
    else:
        symptom_floor = None
    return symptom_floor, acute.get("requiresBikeRest") is True


def _easing(acute: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """What follows a symptom on a morning with no symptom floor of its own (Batch 303)."""

    easing = _mapping(_mapping(acute.get("symptoms")).get("easing"))
    return easing if easing.get("kind") in EASING_KINDS else None


def _hard_ride_today(inputs: GradingInputs) -> bool:
    return not inputs.rest_day and any(
        session.is_bike and session.is_hard for session in inputs.sessions
    )


def grade(inputs: GradingInputs) -> GradedVerdict:
    """The graded verdict for one morning. Pure and deterministic."""

    acute = inputs.acute
    rough = inputs.feel is not None and inputs.feel <= _t("feel_rough_max")
    signals = _signals(inputs)
    readiness_low = _readiness_low(inputs)
    confirmable = _readiness_confirmable(inputs)
    domains = _domains(
        signals,
        sleep_score=inputs.sleep_score_age_adjusted,
        readiness_low=readiness_low,
        confirmable=confirmable,
        # Batch 389: so the reading says when it is not Garmin's own number.
        garmin_sleep_score=inputs.sleep_score_raw,
    )
    status, held = _combine(domains, rough=rough)

    # Age credit may lift a raw-Red night to Amber, but it may never be the only thing
    # between Amber and Green (Batches 170 and 201).
    raw_score = (
        inputs.sleep_score_raw
        if inputs.sleep_score_raw is not None
        else inputs.sleep_score_age_adjusted
    )
    raw_domains = _domains(
        signals, sleep_score=raw_score, readiness_low=readiness_low, confirmable=confirmable
    )
    raw_status, _ = _combine(raw_domains, rough=rough)
    guard = status == "Green" and raw_status == "Amber"
    if guard:
        status, held = "Amber", False

    reasons: list[str] = []
    symptom_floor, bike_rest = _floors(acute)
    if symptom_floor is not None:
        # A reported symptom outranks everything else (Batch 294).
        status, held = "Red", False
        reason = _mapping(acute.get("symptoms")).get("reason")
        if isinstance(reason, str):
            reasons.append(reason)
    if bike_rest:
        # The off-the-bike floors keep the day at least Amber, as they cap it today.
        if status == "Green":
            status, held = "Amber", False
        reasons.append("This morning's readings rule out riding today.")
    # Batch 303: what follows a symptom. An easy day back after a fever is at least
    # Amber whatever is planned; an unanswered chest question eases a hard session and
    # otherwise only asks, so with none planned it changes nothing. Neither is Red. A
    # stricter floor today outranks it: "easy riding only" is not said beside "no riding".
    # Batch 315: an open chest or heart follow-up behaves as the chest question does.
    # Batch 339 (HS332-05): an open chest or heart follow-up applies whatever is planned,
    # so a day with no hard session is not "recovered" beside it and loaded strength
    # becomes mobility; the colour moves only for a hard ride, as before (#386 item 3).
    easing = _easing(acute) if symptom_floor is None and not bike_rest else None
    easing_kind: str | None = None
    easing_reason: str | None = None
    # Batch 364: an open fever follow-up holds whatever is planned, as an easy day back
    # after a fever does, and makes loaded strength mobility, as the chest follow-up does.
    if easing is not None and (
        easing.get("kind") in (EASING_FEVER_RETURN, EASING_CHEST_FOLLOW_UP, EASING_FEVER_FOLLOW_UP)
        or _hard_ride_today(inputs)
    ):
        easing_kind = str(easing["kind"])
        easing_reason = str(easing["reason"]) if isinstance(easing.get("reason"), str) else None
        colour_moves = easing_kind != EASING_CHEST_FOLLOW_UP or _hard_ride_today(inputs)
        if status == "Green" and colour_moves:
            status, held = "Amber", False
        if easing_reason is not None:
            reasons.append(easing_reason)

    missing = _mapping(acute.get("dataSufficiency")).get("status") == "insufficient_data"
    missing_floor = missing and status == "Green"
    if missing_floor:
        # A whole missing Garmin or sleep row holds a Green at Amber, and never makes it
        # Red. Batch 321.2: that is all this floor does. A single missing reading inside a
        # row (last night's HRV, the sleep score) rates as nothing either way, so the
        # morning says so rather than implying the reading was normal.
        status, held = "Amber", False
        reasons.append("Insufficient data to judge today.")
    elif not missing:
        reasons.extend(_missing_readings(inputs))

    if rough:
        reasons.append("He said he feels Rough.")
    for item in domains:
        if item.rating == "none":
            continue
        worst_signal = max(item.signals, key=lambda signal: RATING_ORDER[signal.rating])
        confirmation = " Readiness confirms it." if item.confirmed_by_readiness else ""
        reasons.append(
            f"{item.domain.capitalize()} {item.rating}: {worst_signal.reason}{confirmation}"
        )
    raw_sleep = _sleep_score(raw_score, signal="sleep_score").rating
    age_sleep = _sleep_score(inputs.sleep_score_age_adjusted, signal="sleep_score").rating
    if raw_sleep != age_sleep:
        reasons.append(
            f"Age credit lifts the sleep score from {_n(inputs.sleep_score_raw)} to "
            f"{_n(inputs.sleep_score_age_adjusted)} ({raw_sleep} to {age_sleep})."
        )
    if guard:
        reasons.append(
            "Age credit alone would have made the day Green; on the raw sleep score it is "
            "Amber, so it stays Amber."
        )
    floor = (
        FLOOR_NO_TRAINING
        if symptom_floor == FLOOR_NO_TRAINING
        else FLOOR_BIKE_REST
        if bike_rest
        else symptom_floor
        if symptom_floor is not None
        else FLOOR_HARD_WORK_TO_EASY
        if easing_kind is not None
        else None
    )
    verdict = GradedVerdict(
        status=status,
        held=held,
        domains=domains,
        floor=floor,
        reasons=tuple(reasons),
        rough_check_in=rough,
        age_credit_guard_applied=guard,
        missing_data_floor_applied=missing_floor,
        # When the guard holds the day at Amber, the raw-score pass is the one that
        # explains it: the fair night is one of the things that is off.
        summary=mark_facing_summary(raw_domains if guard else domains, rough=rough),
        easing=easing_kind,
        easing_reason=easing_reason,
        references={
            "readinessLowerQuartile": inputs.readiness_lower_quartile,
            "inRecoveryWeek": inputs.in_recovery_week,
            "recoveryClassBlock": inputs.recovery_class_block,
            # Batch 298: the light week's name, for the plan line and the hero.
            "lightWeek": inputs.light_week,
            "notesFeelNotch": inputs.notes_feel_notch,
            "notesFeelWords": inputs.notes_feel_words,
            # Batch 304: graded with the HRV persistence rule. A morning stored without
            # this key was graded before it, and the replay grades it without the rule.
            "hrvPersistence": inputs.hrv_persistence,
            # Batch 424: for the reads after exercise and, since Batch 425, the brief, which
            # say what came after a dip began.
            HRV_LOW_MORNINGS: _hrv_streak(inputs),
            # Batch 305: graded with the rule that a hard yesterday counts only before a
            # hard session. A morning stored without the key was graded before it.
            "yesterdayCountsOnHardDays": inputs.yesterday_counts_on_hard_days,
            # Batch 306: graded with a tired morning's choices.
            "tiredMorningChoices": inputs.tired_morning_choices,
            # Batch 310: graded with the holiday catch-up, and the nights away it saw.
            "hrvHolidayCatchUp": inputs.hrv_holiday_catch_up,
            "hrvWeekNightsAway": sorted(night.isoformat() for night in inputs.hrv_nights_away),
            # Batch 316: graded with the load ratio from Garmin's high, and recovery time
            # only before a hard session. A morning stored without a key predates it.
            "loadRatioFromHigh": inputs.load_ratio_from_high,
            "recoveryTimeCountsOnHardDays": inputs.recovery_time_counts_on_hard_days,
            # Batch 311: graded with the catch-up reaching any dip, holiday or not.
            "hrvCatchUpAnyDip": inputs.hrv_catch_up_any_dip,
            # Batch 336: graded with a test moved, never eased.
            "testMovedNotEased": inputs.test_moved_not_eased,
            # Batch 406: graded with his first mornings home after a holiday eased, and
            # which of them this is (``None`` on any other morning).
            "easedReturn": inputs.eased_return,
            "holidayReturnDay": inputs.holiday_return_day,
        },
    )
    # Batch 300: a light week holds the session only when nothing is clearly off. A
    # domain marked on Garmin's own sleep score counts even where the age credit lifts
    # it, so the credit is never the only thing between easing and holding.
    clearly_off = any(item.rating == "marked" for item in (*domains, *raw_domains))
    # Batch 306: a tired morning is an Amber with sleep or how he feels clearly off,
    # on the age-adjusted sleep score or on Garmin's own, as Batch 300 reads it.
    tired = (
        inputs.tired_morning_choices
        and verdict.status == "Amber"
        and any(
            item.rating == "marked" and item.domain in (DOMAIN_SLEEP, DOMAIN_SUBJECTIVE)
            for item in (*domains, *raw_domains)
        )
    )
    # Batch 313: what made a tired morning tired, for today's call's words. Sleep leads
    # when both are marked (313, settled at its start); Garmin's own score counts, as
    # above, so a night the age credit lifted is still the sleep wording.
    tired_by = (
        None
        if not tired
        else "sleep"
        if any(
            item.rating == "marked" and item.domain == DOMAIN_SLEEP
            for item in (*domains, *raw_domains)
        )
        else "feel"
    )
    return replace(
        verdict,
        actions=session_actions(verdict, inputs, clearly_off=clearly_off, tired=tired),
        references={**verdict.references, "tiredBy": tired_by},
    )


# -- the Mark-facing words (Batch 296) ----------------------------------------------------
#
# Signed off by Craig on Mark's behalf on 29 Sep 2026
# (docs/drafts/2026-09-29-batch-296-wording.md). They lead with his own numbers.

_COUNT_WORDS: Final = ("One", "Two", "Three", "Four")


def _trim(value: float | None, places: int = 2) -> str:
    """``1.35`` and ``1.6``, not ``1.60``."""

    if value is None:
        return "unknown"
    text = f"{value:.{places}f}".rstrip("0").rstrip(".")
    return text or "0"


def _against(signal: SignalReading) -> str:
    """``48 ms against 53``, his week against the usual it was judged by.

    Batch 317: in a recovery week that is his recovery-week usual, not the usual every
    other line quotes, so the words say so.

    Batch 415: his week is Garmin's 7-day average, the figure he sees everywhere else; the
    two can round a point apart, and a brief then gave both. The engine's own mean is
    printed only when Garmin sent none, or when Garmin's is not under the usual these words
    say it is below.
    """

    value, usual = signal.value, signal.usual
    garmin = signal.garmin_week_ms
    if garmin is not None and (usual is None or round(garmin) < round(usual)):
        value = garmin
    text = (
        f"{_n(round(value) if value is not None else None)} ms against "
        f"{_n(round(usual) if usual is not None else None)}"
    )
    return f"{text}, your usual for a recovery week" if signal.recovery_week else text


def _whole(value: float | None) -> str:
    """His usual HRV as every line gives it: a whole ms (Batch 317)."""

    return _n(round(value) if value is not None else None)


def mark_facing_phrase(signal: SignalReading) -> str:
    """One signal, in Mark's words, with his numbers."""

    marked = signal.rating == "marked"
    value, usual = signal.value, signal.usual
    # Batch 311: a dip catching up without a holiday reads as a mild week, in its
    # signed-off words; only the holiday has words of its own (Batch 310).
    if signal.signal in {"hrv_7_day", "hrv_7_day_catching_up_dip"}:
        lead = "well below" if marked else "below"
        return f"your HRV has been {lead} your usual this week ({_against(signal)})"
    if signal.signal == "hrv_7_day_persistent":
        # Batch 304: a dip that has lasted. The count is mornings of his 7-day average,
        # not low nights, so the words name the average (signed off 3 Oct 2026).
        return (
            f"your 7-day HRV average has been below your usual for {_n(signal.streak)} "
            f"mornings running ({_against(signal)})"
        )
    if signal.signal == "hrv_7_day_catching_up":
        # Batch 310: after a holiday, his nights back but the average still catching up
        # (signed off by Craig on Mark's behalf, 4 Oct 2026).
        return (
            f"your HRV is back to normal, but your 7-day average is still catching up after "
            f"your holiday ({_against(signal)})"
        )
    if signal.signal == "hrv_7_day_low_night":
        return (
            f"your HRV has been below your usual this week and was low again last night "
            f"({_n(value)} ms against a usual {_whole(usual)})"
        )
    if signal.signal == "hrv_overnight":
        lead = "dropped sharply" if marked else "was low"
        return f"your HRV {lead} last night ({_n(value)} ms against a usual {_whole(usual)})"
    if signal.signal == "resting_hr_two_mornings":
        return "your resting heart rate has been a little up two mornings running"
    if signal.signal == "resting_hr":
        rise = value - usual if value is not None and usual is not None else None
        return f"your resting heart rate is up {_n(rise)} bpm"
    if signal.signal == "sleep_score":
        quality = "a very poor" if marked else "a fair"
        return f"{quality} night's sleep ({_sleep_figure(signal)})"
    if signal.signal == "total_sleep":
        length = "a very short" if marked else "a short"
        hours = value / 60 if value is not None else None
        return f"{length} night ({_trim(hours, 1)} hours)"
    if signal.signal == "acwr":
        pace = "climbing fast" if marked else "climbing"
        return f"your training load is {pace} (ratio {_trim(value)})"
    if signal.signal == "recovery_time":
        return f"{_n(round(value) if value is not None else None)} hours of recovery still to go"
    if signal.signal == "yesterday_load":
        # Batch 298: "yesterday was a hard day" read as criticism of a session his own
        # plan set. What is off is the recovery, not the day (signed off 1 Oct 2026).
        return "you're still recovering from yesterday's hard session"
    if signal.signal == "feel":
        return "you said you feel well below par" if marked else "you said you feel a bit below par"
    if signal.signal == "notes_feel":
        # Batch 297: his own words from the check-in note.
        words = signal.reason.removeprefix("His note: ").rstrip(".")
        return f"you wrote {words}"
    return signal.reason


def _sleep_figure(signal: SignalReading) -> str:
    """The sleep score inside Home's line, as in "a fair night's sleep (score 63)".

    Batch 389 (Craig chose option C, 15 Nov): an age-adjusted number that differs from
    Garmin's says so and names Garmin's beside it, "age-adjusted score 71; Garmin's score
    63". Garmin's own number keeps the signed-off "score 63": on a night with no age
    credit, and when the age-credit guard explains the day on the raw score.
    """

    if signal.garmin_score is None:
        return f"score {_n(signal.value)}"
    return f"age-adjusted score {_n(signal.value)}; Garmin's score {_n(signal.garmin_score)}"


def _domain_phrase(item: DomainRating) -> str:
    worst = max(item.signals, key=lambda signal: RATING_ORDER[signal.rating])
    if item.confirmed_by_readiness and worst.signal == "sleep_score" and worst.rating == "mild":
        # Batch 317: readiness makes a fair night clearly off, and "clearly off: a fair
        # night's sleep" said both at once. The words name what
        # readiness adds instead.
        return (
            f"last night's sleep ({_sleep_figure(worst)}), which your readiness says left "
            "you less recovered than the score suggests"
        )
    phrase = mark_facing_phrase(worst)
    return f"{phrase} (your readiness agrees)" if item.confirmed_by_readiness else phrase


def _join(phrases: Sequence[str]) -> str:
    if len(phrases) <= 1:
        return "".join(phrases)
    return ", ".join(phrases[:-1]) + ", and " + phrases[-1]


def _count(number: int) -> str:
    return _COUNT_WORDS[number - 1] if 0 < number <= len(_COUNT_WORDS) else str(number)


def mark_facing_summary(domains: Sequence[DomainRating], *, rough: bool) -> str:
    """Why today is this colour, in one line that leads with his own numbers."""

    if rough:
        return "You said you feel rough."
    marked = [_domain_phrase(item) for item in domains if item.rating == "marked"]
    mild = [_domain_phrase(item) for item in domains if item.rating == "mild"]
    if not marked and not mild:
        # Batch 407 (words signed off by Craig 24 Dec): nothing rated off is not every
        # reading inside its range, and the metrics list can show one just outside.
        return "Nothing is far enough from your usual to change today."
    if not marked:
        noun = "thing is" if len(mild) == 1 else "things are"
        return f"{_count(len(mild))} {noun} a little off: {_join(mild)}."
    if not mild:
        noun = "thing is" if len(marked) == 1 else "things are"
        return f"{_count(len(marked))} {noun} clearly off: {_join(marked)}."
    noun = "thing is" if len(marked) == 1 else "things are"
    return (
        f"{_count(len(marked))} {noun} clearly off, and {_count(len(mild)).lower()} a little "
        f"off: {_join(marked + mild)}."
    )


# -- the session-aware actions (295.5): computed and reported, not applied ---------------


def session_actions(
    verdict: GradedVerdict, inputs: GradingInputs, *, clearly_off: bool, tired: bool = False
) -> tuple[SessionAction, ...]:
    """What the graded verdict would do to each live session today.

    ``clearly_off`` is whether any domain is marked, on the age-adjusted sleep score or
    on Garmin's own (Batch 300): a light week holds the session only when it is not.
    ``tired`` is whether this is an Amber with sleep or how he feels marked (Batch 306).
    """

    if inputs.rest_day:
        return ()
    actions: list[SessionAction] = []
    for session in inputs.sessions:
        action, detail = _session_action(
            verdict,
            session,
            inputs.recovery_class_block,
            inputs.light_week,
            clearly_off=clearly_off,
            tired=tired,
            test_moved_not_eased=inputs.test_moved_not_eased,
            first_days_back=inputs.eased_return and inputs.holiday_return_day is not None,
        )
        actions.append(
            SessionAction(
                session_id=session.id,
                title=session.title,
                workout_type=session.workout_type,
                is_key=session.is_key,
                is_hard=session.is_hard,
                action=action,
                detail=detail,
            )
        )
    return tuple(actions)


def _session_action(
    verdict: GradedVerdict,
    session: PlannedSession,
    recovery_class_block: bool,
    light_week: str | None = None,
    *,
    clearly_off: bool = False,
    tired: bool = False,
    test_moved_not_eased: bool = False,
    first_days_back: bool = False,
) -> tuple[str, str]:
    """One session's action. ``first_days_back`` is Batch 406's: one of his first mornings
    home after a holiday of five or more nights, graded with the rule."""

    if verdict.floor == FLOOR_NO_TRAINING:
        return ACTION_NO_TRAINING, "No training of any kind today."
    if verdict.floor == FLOOR_BIKE_REST and session.is_bike:
        return ACTION_OFF_THE_BIKE, "This morning's readings rule out riding."
    # Batch 368.4 (FC360-05 = CI359-04): the signal that rules out riding rules out loaded
    # legs too. Proved on 12,960 mornings: loaded strength stayed "as planned" under it.
    if verdict.floor == FLOOR_BIKE_REST and _loaded_strength(session):
        return (
            ACTION_MOBILITY_INSTEAD,
            "This morning's readings rule out loaded training: gentle mobility instead of "
            "strength.",
        )
    if verdict.easing == EASING_CHEST_FOLLOW_UP and _loaded_strength(session):
        return (
            ACTION_MOBILITY_INSTEAD,
            "Chest or heart symptoms reported and not yet checked: gentle mobility instead of "
            "loaded strength until he has spoken to his GP or 111.",
        )
    if verdict.easing == EASING_FEVER_FOLLOW_UP and _loaded_strength(session):
        return (
            ACTION_MOBILITY_INSTEAD,
            "A fever, aches or a chest infection reported and not yet gone: gentle mobility "
            "instead of loaded strength until it has.",
        )
    if not session.is_bike:
        return ACTION_AS_PLANNED, "Not a ride; the verdict's ride changes do not apply."
    if verdict.status == "Red":
        if session.is_hard:
            return ACTION_RECOVERY, "Red: an easy recovery spin instead."
        return ACTION_SHORTENED_Z2, "Red: Zone 2 kept, shorter."
    # Batch 303: what follows a symptom outranks the light-week hold and the Amber
    # ease. A hard session held at its targets, or eased a zone, is still hard work.
    if verdict.floor == FLOOR_HARD_WORK_TO_EASY and session.is_hard:
        if verdict.easing == EASING_CHEST_QUESTION:
            return (
                ACTION_RECOVERY,
                "His note may mean a chest or heart symptom and he has not answered: an "
                "easy spin instead until he does.",
            )
        # Batch 315: after a chest or heart report, until he says he has been checked.
        if verdict.easing == EASING_CHEST_FOLLOW_UP:
            return (
                ACTION_RECOVERY,
                "Chest or heart symptoms reported and not yet checked: an easy spin instead "
                "until he has spoken to his GP or 111.",
            )
        if verdict.easing == EASING_FEVER_FOLLOW_UP:
            return (
                ACTION_RECOVERY,
                "A fever, aches or a chest infection reported and not yet gone: an easy spin "
                "instead until it has.",
            )
        # Batch 370.3: a very high blood pressure on this morning's check-in.
        if verdict.easing == EASING_BLOOD_PRESSURE:
            return (
                ACTION_RECOVERY,
                "Very high blood pressure this morning: an easy spin instead until he has "
                "spoken to his GP or 111.",
            )
        return ACTION_RECOVERY, "An easy day back after a fever: an easy spin instead."
    # Batch 336 (CI330-03): wherever the session below would be held, picked or eased,
    # a test is ridden as planned or moved. Red and the floors above stay: they rule
    # out hard work today, which is not an eased test. Batch 406: and so on his first
    # mornings home after a holiday, whatever the colour.
    if (
        test_moved_not_eased
        and session.is_test
        and (verdict.status == "Amber" or verdict.held or first_days_back)
    ):
        return (
            ACTION_MOVE_TEST,
            "A test: ride it as planned or move it to a fresher day this week; ridden eased "
            "or tired it gives a false FTP.",
        )
    # Batch 300 (Craig, 1 Oct 2026): a light week holds the session on a mild concern,
    # and on an Amber made of two. A marked domain takes the ordinary action below, as
    # in any other week: W12's sweet spot is not ridden in full after a sub-60 night.
    # Batch 406: his first mornings home after a holiday hold a light week's session too.
    if (
        recovery_class_block
        and not clearly_off
        and (verdict.status == "Amber" or verdict.held or first_days_back)
    ):
        return (
            ACTION_HOLD_TARGETS,
            f"A planned {light_week or 'recovery'} week is already light: hold the session.",
        )
    # Batch 306 (Craig, 3 Oct 2026): on a tired Amber he picks. A tired morning has a
    # marked domain, so the light-week hold above has already passed it by.
    if verdict.status == "Amber" and tired:
        if session.is_hard:
            return (
                ACTION_PICK_ZONE2_OR_TEMPO,
                "A tired morning: he picks easy Zone 2 or tempo, full length either way; "
                "picking neither leaves the planned session.",
            )
        if session.is_key:
            return (
                ACTION_OFFER_SHORTER,
                "A tired morning: the long ride is offered shorter in one tap; it stays "
                "at full length unless he takes it.",
            )
    if verdict.status == "Amber":
        if session.is_hard:
            return ACTION_EASE_HARD, "Amber: hard work eased a zone."
        return ACTION_AS_PLANNED, "Amber: Zone 2 kept at full length."
    # Batch 406 (Craig's option a, 7 Dec 2026): on his first mornings home after a holiday
    # of five or more nights a hard ride is eased a zone at full length, whatever the
    # colour. Red, the floors, a test, a light week and a tired morning's choice are all
    # decided above, so this only ever adds caution to a Green morning.
    if first_days_back and session.is_hard:
        return ACTION_EASE_HARD, "First days back from a holiday: hard work eased a zone."
    if verdict.held and session.is_hard:
        return (
            ACTION_MOVE_OR_HOLD,
            "One mild concern: move it to a better day this week if there is one, "
            "otherwise ride it with the targets held.",
        )
    return ACTION_AS_PLANNED, "As planned."


def _loaded_strength(session: PlannedSession) -> bool:
    """A strength session that loads him: every weights type but the recovery one."""

    workout_type = (session.workout_type or "").strip().lower()
    return (
        not session.is_bike
        and category_for_workout_type(workout_type) == DAY_CATEGORY_WEIGHTS
        and workout_type != "strength_recovery"
    )


def classify_session(
    *,
    session_id: str | None,
    title: str | None,
    workout_type: str | None,
    planned_minutes: int | None,
    ir: Mapping[str, Any] | None,
    is_test: bool = False,
) -> PlannedSession:
    """Classify one session from its structured IR (the scaling rule's own tests)."""

    is_bike = is_bike_workout_type(workout_type)
    ir_dict = dict(ir) if isinstance(ir, Mapping) else None
    has_vo2 = bool(is_bike and ir_dict is not None and ir_has_vo2(ir_dict)) or (
        is_bike and ir_dict is None and "vo2" in (workout_type or "").lower()
    )
    endurance = bool(ir_dict is not None and ir_is_endurance(ir_dict))
    is_hard = bool(is_bike and (has_vo2 or (ir_dict is not None and not endurance)))
    long_ride = bool(
        is_bike
        and not is_hard
        and planned_minutes is not None
        and planned_minutes >= _t("long_ride_minutes")
    )
    return PlannedSession(
        id=session_id,
        title=title,
        workout_type=workout_type,
        planned_minutes=planned_minutes,
        is_bike=is_bike,
        is_hard=is_hard,
        has_vo2=has_vo2,
        is_key=bool(has_vo2 or is_hard or long_ride),
        is_test=bool(is_bike and is_test),
    )


def is_test_workout(workout: Any) -> bool:
    """Is a plan row (or a transient copy) an FTP test? (Batch 336)

    The plan marks a test only in its structured workout (``"test": "ramp"``, from
    ``next_plan.ramp_test``); stored morning packets carry it, so a replay sees it too.
    """
    structured = getattr(workout, "structured_workout", None)
    return isinstance(structured, Mapping) and bool(structured.get("test"))


def classify_planned_workout(workout: Any) -> PlannedSession:
    """``classify_session`` for a ``PlannedWorkout`` row or a transient copy of one."""

    try:
        ir: Mapping[str, Any] | None = build_structured_workout_ir(workout)
    except HTTPException:
        ir = None
    return classify_session(
        session_id=str(workout.id) if getattr(workout, "id", None) is not None else None,
        title=getattr(workout, "title", None),
        workout_type=getattr(workout, "workout_type", None),
        planned_minutes=getattr(workout, "planned_duration_min", None),
        ir=ir,
        is_test=is_test_workout(workout),
    )


# -- reading a stored morning (Batch 296) ------------------------------------------------

#: The engine that set a stored morning's colour. Absent on every packet written
#: before Batch 296, which the rule ladder decided. The ladder is gone (Batch 308), but
#: those mornings are never rewritten, so they are still read as it left them.
ENGINE_LADDER: Final = "ladder"
ENGINE_GRADED: Final = "graded"

#: Actions that change a ride, and the verdict transform each one takes.
RIDE_TRANSFORMS: Final[dict[str, str]] = {
    "ease_hard": "Amber",
    "recovery": "Red",
    "shortened_zone2": "Red",
    # Batch 306: the version offered by default. The pick's tempo version is built
    # when he chooses it; the shorter ride stands only if he approves it.
    ACTION_PICK_ZONE2_OR_TEMPO: TRANSFORM_TIRED_ZONE2,
    ACTION_OFFER_SHORTER: TRANSFORM_SHORTER,
}


log = structlog.get_logger(__name__)


def stored_engine(packet: Any) -> str:
    """Which engine decided a stored morning packet's colour."""

    verdict = packet.get("verdict") if isinstance(packet, Mapping) else None
    engine = verdict.get("engine") if isinstance(verdict, Mapping) else None
    if engine == ENGINE_GRADED:
        return ENGINE_GRADED
    subject_date = packet.get("subjectDate") if isinstance(packet, Mapping) else None
    try:
        written_after_switch = date.fromisoformat(str(subject_date)) > date(2026, 9, 30)
    except ValueError:
        written_after_switch = False
    if engine is None and written_after_switch:
        log.error("stored_morning_missing_engine", subject_date=subject_date)
        return ENGINE_GRADED
    return ENGINE_LADDER


def stored_actions(packet: Any) -> dict[str, str]:
    """``{planned workout id: action}`` from a graded morning packet, else empty."""

    verdict = packet.get("verdict") if isinstance(packet, Mapping) else None
    graded = verdict.get("graded") if isinstance(verdict, Mapping) else None
    actions = graded.get("actions") if isinstance(graded, Mapping) else None
    if not isinstance(actions, list):
        return {}
    return {
        str(item["plannedWorkoutId"]): str(item["action"])
        for item in actions
        if isinstance(item, Mapping)
        and item.get("plannedWorkoutId") is not None
        and isinstance(item.get("action"), str)
    }


def stored_rest_day(packet: Any) -> bool:
    """Was a stored morning a rest day: a holiday, or every session skipped? (Batch 299)"""

    rest_day = packet.get("restDay") if isinstance(packet, Mapping) else None
    if isinstance(rest_day, Mapping) and isinstance(rest_day.get("isRestDay"), bool):
        return bool(rest_day["isRestDay"])
    verdict = packet.get("verdict") if isinstance(packet, Mapping) else None
    return isinstance(verdict, Mapping) and verdict.get("isRestDay") is True


def stored_seen_workouts(packet: Any) -> frozenset[str]:
    """The planned workout ids a stored morning packet saw (Batch 299)."""

    planned = packet.get("plannedWorkouts") if isinstance(packet, Mapping) else None
    if not isinstance(planned, list):
        return frozenset()
    return frozenset(
        str(item["id"]) for item in planned if isinstance(item, Mapping) and item.get("id")
    )


def ride_transform(
    status: str | None,
    *,
    graded: bool,
    action: str | None,
) -> str | None:
    """The verdict transform a ride takes this morning, or ``None`` for as planned.

    A morning the rule ladder decided (stored before 30 Sep 2026) transforms every ride
    on an Amber or Red morning. The graded verdict
    transforms a ride only when its session action changes it: a held or moved
    session, and a Zone 2 ride on an Amber morning, are ridden as planned. A ride the
    morning packet did not see falls back to the colour.

    Batch 406: a hard ride eased on one of his first mornings home after a holiday is eased
    whatever the colour, so on a Green morning it takes Amber's easing, offered as on Amber.
    """
    if graded and status == "Green" and action == ACTION_EASE_HARD:
        return RIDE_TRANSFORMS[ACTION_EASE_HARD]
    if status not in {"Amber", "Red"}:
        return None
    if not graded:
        return status
    if action is None:
        return status
    return RIDE_TRANSFORMS.get(action)


# -- the inputs, built one way for the live morning and the replay (Batch 296) -----------

#: Block types whose nights form his recovery-week HRV normal (Batch 275's grouping).
RECOVERY_WEEK_TYPES: Final = ("recovery", "rest", "taper")
#: Block types in which the plan is already light, so a mild concern holds the session
#: (the app's recovery-class blocks since Batch 182). Since Batch 300 a marked one eases
#: the hard work as in any other week.
RECOVERY_CLASS_TYPES: Final = ("recovery", "rest", "taper", "consolidation")
LIVE_SESSION_EXCLUDED: Final = frozenset({"completed", "skipped"})


class _Block(Protocol):
    start_date: date
    end_date: date
    block_type: str | None


def block_flags(day: date, blocks: Sequence[_Block]) -> tuple[bool, bool]:
    """(in a recovery or taper week, in a recovery-class block)."""

    for block in blocks:
        if block.start_date <= day <= block.end_date:
            block_type = (block.block_type or "").lower()
            return (
                any(kind in block_type for kind in RECOVERY_WEEK_TYPES),
                any(kind in block_type for kind in RECOVERY_CLASS_TYPES),
            )
    return False, False


#: The order a light week's name is read in, most specific first (Batch 298).
LIGHT_WEEK_NAMES: Final = ("consolidation", "taper", "recovery", "rest")


def light_week_name(day: date, blocks: Sequence[_Block]) -> str | None:
    """The kind of light week ``day`` sits in, as his plan names it, or ``None``.

    Batch 298: every light week was "a planned recovery week" in the words, W12's
    consolidation included. The words now name the week the plan does.
    """

    for block in blocks:
        if block.start_date <= day <= block.end_date:
            block_type = (block.block_type or "").lower()
            return next((name for name in LIGHT_WEEK_NAMES if name in block_type), None)
    return None


def recovery_week_nights(blocks: Sequence[_Block]) -> frozenset[date]:
    nights: set[date] = set()
    for block in blocks:
        block_type = (block.block_type or "").lower()
        if not any(kind in block_type for kind in RECOVERY_WEEK_TYPES):
            continue
        day = block.start_date
        while day <= block.end_date:
            nights.add(day)
            day += timedelta(days=1)
    return frozenset(nights)


def week_nights_away(subject_date: date, windows: Sequence[HolidayWindow]) -> frozenset[date]:
    """The nights of this morning's 7-night HRV week he slept away (Batch 310).

    A night is dated by the morning after it, as his HRV reading is, and a holiday
    window is read end-exclusive, as the bedroom reads it
    (:func:`holiday_pause.holiday_windows_away_overnight`): the night dated ``D`` was
    away when ``D - 1`` falls inside a window's ``[start, end)``. He is home on the
    evening of the end date, and the morning he flies out follows a night at home, so
    a holiday of 2-11 May is away on the nights dated 3-11 May. Reading the
    morning itself inside ``[start, end]`` would count 2 May, a night at home.
    """

    week_start = subject_date - timedelta(days=int(_t("hrv_week_nights")) - 1)
    nights = (week_start + timedelta(days=offset) for offset in range(int(_t("hrv_week_nights"))))
    return frozenset(
        night
        for night in nights
        if holiday_windows_away_overnight(windows, night - timedelta(days=1))
    )


def holiday_return_day(subject_date: date, windows: Sequence[HolidayWindow]) -> int | None:
    """Which of his first mornings home after a long holiday ``subject_date`` is (Batch 406).

    ``1`` is the morning after a holiday window's end date, the day his plan picks up again:
    a holiday skips its sessions up to and including its end date, and Resume ends it the
    day before he is back (``holiday_pause``). Only a holiday of at least
    ``holiday_return_min_nights`` nights counts, for ``holiday_return_mornings`` mornings.
    ``None`` on any other morning, and on one another holiday covers. A resumed window counts
    as it is stored: it records where he was.
    """

    if holiday_windows_covering_date(windows, subject_date):
        return None
    days = [
        (subject_date - window.end_date).days
        for window in windows
        if (window.end_date - window.start_date).days >= _t("holiday_return_min_nights")
    ]
    back = [day for day in days if 1 <= day <= _t("holiday_return_mornings")]
    return min(back) if back else None


def hrv_normal_leave_out(
    subject_date: date, windows: Sequence[HolidayWindow], nights: Iterable[date]
) -> frozenset[date]:
    """The nights Batch 311 (e) leaves out of his HRV normal for this morning.

    The 7 nights the morning judges, and each of ``nights`` he slept away, dated by the
    morning after, as :func:`week_nights_away` reads them. A replay switch that is off
    in production.
    """

    week = int(_t("hrv_week_nights"))
    judged = {subject_date - timedelta(days=offset) for offset in range(week)}
    away = {
        night
        for night in nights
        if holiday_windows_away_overnight(windows, night - timedelta(days=1))
    }
    return frozenset(judged | away)


def build_grading_inputs(
    *,
    subject_date: date,
    acute: Mapping[str, Any],
    last_night_hrv_ms: float | None,
    hrv_history: Mapping[date, float],
    sleep_score_raw: int | None,
    sleep_score_age_adjusted: int | None,
    sleep_minutes: float | None,
    sleep_minutes_history: Mapping[date, float],
    acwr: float | None,
    recovery_time_min: float | None,
    yesterday_load: str | None,
    feel: int | None,
    feel_history: Mapping[date, int],
    readiness_level: str | None,
    readiness_score: float | None,
    readiness_lower_quartile: float | None,
    planned_workouts: Sequence[Any],
    rest_day: bool,
    blocks: Sequence[_Block],
    notes_feel_notch: int = 0,
    notes_feel_words: str | None = None,
    holiday_windows: Sequence[HolidayWindow] = (),
    garmin_hrv_status: str | None = None,
    garmin_hrv_weekly_ms: float | None = None,
    garmin_hrv_baseline_low_ms: float | None = None,
) -> GradingInputs:
    """One morning's inputs, from its own readings and the rows dated before it.

    The live morning and the replay both call this, so the colour production shows
    and the colour the replay computes can only differ if the rows themselves did.
    """

    day = subject_date
    nights = [
        (night, float(value))
        for night, value in hrv_history.items()
        if SPO2_HRV_RELIABLE_FROM <= night < day and value is not None
    ]
    if last_night_hrv_ms is not None:
        nights.append((day, float(last_night_hrv_ms)))
    sleep_window = day - timedelta(days=int(_t("sleep_duration_window_days")))
    feel_window = day - timedelta(days=int(_t("feel_window_days")))
    in_recovery_week, recovery_class = block_flags(day, blocks)
    live = [
        workout
        for workout in planned_workouts
        if getattr(workout, "status", None) not in LIVE_SESSION_EXCLUDED
    ]
    return GradingInputs(
        subject_date=day,
        acute=acute,
        hrv_nights=tuple(sorted(nights)),
        hrv_history_nights_away=frozenset(
            night
            for night, _ in nights
            if holiday_windows_away_overnight(holiday_windows, night - timedelta(days=1))
        ),
        recovery_week_nights=recovery_week_nights(blocks),
        in_recovery_week=in_recovery_week,
        recovery_class_block=recovery_class,
        light_week=light_week_name(day, blocks) if recovery_class else None,
        sleep_score_raw=sleep_score_raw,
        sleep_score_age_adjusted=sleep_score_age_adjusted,
        sleep_minutes=sleep_minutes,
        sleep_minutes_history=tuple(
            minutes
            for night, minutes in sorted(sleep_minutes_history.items())
            if sleep_window <= night < day and minutes
        ),
        acwr=acwr,
        recovery_time_min=recovery_time_min,
        yesterday_load=yesterday_load,
        feel=feel,
        feel_history=tuple(
            score for night, score in sorted(feel_history.items()) if feel_window <= night < day
        ),
        readiness_level=readiness_level,
        readiness_score=readiness_score,
        readiness_lower_quartile=readiness_lower_quartile,
        sessions=tuple(classify_planned_workout(workout) for workout in live),
        rest_day=rest_day,
        notes_feel_notch=max(0, min(1, notes_feel_notch)),
        notes_feel_words=notes_feel_words,
        hrv_nights_away=week_nights_away(day, holiday_windows),
        holiday_return_day=holiday_return_day(day, holiday_windows),
        garmin_hrv_weekly_ms=garmin_hrv_weekly_ms,
        garmin_hrv_below_balanced=garmin_hrv_below_balanced(
            garmin_hrv_status, garmin_hrv_weekly_ms, garmin_hrv_baseline_low_ms
        ),
    )


def garmin_hrv_below_balanced(
    status: str | None, weekly_ms: float | None, baseline_low_ms: float | None
) -> bool:
    """Garmin's HRV status is below Balanced: Low or Poor, or Unbalanced under its baseline.

    Unbalanced also covers a 7-day average above Garmin's baseline, which lowers nothing,
    so it counts only with the average under the baseline's low end (Batch 311).
    """

    level = (status or "").upper()
    if level in {"LOW", "POOR"}:
        return True
    return (
        level == "UNBALANCED"
        and weekly_ms is not None
        and baseline_low_ms is not None
        and weekly_ms < baseline_low_ms
    )


def readiness_lower_quartile(baseline: Any) -> float | None:
    """His usual readiness floor, once the baseline holds enough mornings."""

    if baseline is None or getattr(baseline, "sample_count", 0) < _t("hrv_baseline_min_nights"):
        return None
    value = getattr(baseline, "lower_quartile_value", None)
    return float(value) if value is not None else None

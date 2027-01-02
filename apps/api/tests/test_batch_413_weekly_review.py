"""Batch 413: the weekly review is given the week itself, and its claims are read back.

``review_week`` hands the review every morning, what was off on the cautious ones, his
dumbbells apart from his circuits and his key sessions by the plan's own type.
``review_check`` reads the written review back against the same figures: one repair call is
asked to mend what it got wrong, and what is left reaches Craig. Every week here is invented.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import (
    Activity,
    Analysis,
    DailyMetric,
    KnowledgeBase,
    MetricBaseline,
    PlanBlock,
    PlannedWorkout,
    Sleep,
)
from src.models.profile import Profile, UserRole
from src.services import review_check, reviews
from src.services.admin_alerts import KIND_BRIEF_CHECK
from src.services.coach_policy import KNOWN_DISRUPTION_RULE
from src.services.insights import EarlyWarningResult
from src.services.plain_words_repair import (
    OUTCOME_ERROR,
    OUTCOME_REJECTED,
    OUTCOME_REPAIRED,
)
from src.services.review_check import (
    MISS_ADVICE_DIFFERENCE,
    MISS_CAUSE_DENIED,
    MISS_CAUSE_LEFT_OUT,
    MISS_CHECK_FAILED,
    MISS_EARLY_WARNING,
    MISS_KEPT_MOVING,
    MISS_KEY_SESSION_MISSED,
    MISS_KEY_SESSIONS,
    MISS_MORNING_FIGURE,
    MISS_PLAN_WEEK,
    MISS_RANGE_SIDE,
    MISS_STRENGTH_DAYS,
    MISS_STRENGTH_RATE,
    MISS_SYMPTOM_HOLD,
    MISS_THIRD_PERSON,
    MISS_UNKNOWN_FIGURES,
    MISS_USUAL_RANGE,
    MISS_WORDING,
    REVIEW_CHECK_KEY,
    check_review,
    read_back,
    repair_review,
)
from src.services.review_week import (
    HRV,
    KIND_LONG_RIDE,
    KIND_SWEET_SPOT,
    KIND_TEST,
    KIND_VO2,
    READINESS,
    RESTING_HR,
    SLEEP_SCORE,
    causes_by_morning,
    early_warning_packet,
    key_session_kind,
    key_session_packet,
    key_session_rollup,
    latest_run,
    strength_packet,
    week_by_morning,
    what_was_off,
)
from src.services.reviews import (
    HOLD_FLOOR,
    HOLD_FOLLOW_UP,
    ClaudeReviewResult,
    ReviewDay,
    ReviewService,
    cautious_day_rollup,
)
from src.services.strength_brief import StrengthSession, compute_strength_rollup
from src.services.symptom_check import (
    SYMPTOM_FLOORS,
    SYMPTOMS_FEVER_ACHES,
    plain_floor_reason,
)
from src.services.tonight_advice import (
    ADVICE_LOAD,
    FOLLOWED,
    NOT_FOLLOWED,
    AdviceNight,
    review_summary,
)
from src.services.verdict_grading import (
    FLOOR_BIKE_REST,
    FLOOR_HARD_WORK_TO_EASY,
    classify_planned_workout,
)
from src.services.week_ahead import _focus_week
from tests.test_executable_coaching import ENDURANCE_WITH_SPRINTS_STRUCTURED

MONDAY = date(2026, 3, 2)
SUNDAY = MONDAY + timedelta(days=6)

#: An invented week that turned on Thursday: (readiness, HRV, resting heart rate, sleep score).
MORNINGS = (
    (82, 61, 52, 88),
    (64, 58, 53, 79),
    (31, 52, 56, 62),
    (28, 50, 57, 66),
    (55, 55, 54, 81),
    (71, 59, 52, 86),
    (76, 60, 51, 90),
)
BANDS = {
    "readiness_score": {"lowerQuartile": 66, "upperQuartile": 84, "median": 75},
    "hrv_7_day_avg_ms": {"lowerQuartile": 54, "upperQuartile": 60, "median": 57},
    "resting_heart_rate_bpm": {"lowerQuartile": 51, "upperQuartile": 53, "median": 52},
    "sleep_score": {"lowerQuartile": 74, "upperQuartile": 88, "median": 81},
}


def _days(mornings: Any = MORNINGS) -> list[ReviewDay]:
    return [
        ReviewDay(
            day=MONDAY + timedelta(days=offset),
            readiness_score=readiness,
            hrv_ms=hrv,
            resting_hr_bpm=resting,
            sleep_score=sleep,
        )
        for offset, (readiness, hrv, resting, sleep) in enumerate(mornings)
    ]


def _read(verdict: str, *domains: tuple[str, str], **fields: Any) -> SimpleNamespace:
    """A stored morning's projection, as ``ReviewService._morning_reads`` gives it."""

    values: dict[str, Any] = {"engine": "graded", "held": None, "floor": None, **fields}
    return SimpleNamespace(
        verdict=verdict,
        domains=[
            {
                "domain": domain,
                "rating": "mild",
                "signals": [{"signal": name, "rating": "mild"} for name in signals.split()],
            }
            for domain, signals in domains
        ],
        **values,
    )


READS = [
    _read("Green"),
    _read("Amber", ("load", "")),
    _read("Red", ("load", ""), ("sleep", ""), ("autonomic", "hrv_vs_baseline resting_hr")),
    _read("Amber", ("load", ""), ("sleep", ""), ("autonomic", "hrv_vs_baseline")),
    _read("Amber", ("load", "")),
    _read("Green"),
    _read("Green"),
]


def _workout(offset: int, workout_type: str, minutes: int, status: str = "planned", **fields: Any):
    return SimpleNamespace(
        id=uuid.uuid5(uuid.NAMESPACE_OID, f"{offset}-{workout_type}"),
        workout_date=MONDAY + timedelta(days=offset),
        workout_type=workout_type,
        planned_duration_min=minutes,
        title=fields.pop("title", workout_type),
        status=status,
        structured_workout=fields.pop("structured_workout", None),
        intensity_target=None,
    )


VO2 = _workout(1, "bike_vo2", 53, "completed", title="VO2")
SWEET_SPOT = _workout(3, "bike_sweet_spot", 100, title="Sweet Spot")
LONG_RIDE = _workout(5, "bike_endurance", 170, "completed", title="Long Z2")


def _done(title: str, kind: str, minutes: float, matched: Any = None) -> dict[str, Any]:
    return {
        "title": title,
        "activityType": kind,
        "durationMin": minutes,
        "matchedPlannedWorkout": {"id": str(matched.id)} if matched is not None else None,
    }


def _training_week() -> dict[str, Any]:
    """The weekly packet's ``trainingWeekSoFar``: what he did each day, and what was planned."""

    executed = {
        0: [_done("Dumbbell full body", "strength_training", 35)],
        1: [_done("VO2", "virtual_ride", 53, VO2)],
        2: [_done("Morning circuit", "strength_training", 9)],
        3: [_done("Easy spin", "indoor_cycling", 35)],
        4: [_done("Dumbbell legs", "strength_training", 35)],
        5: [_done("Long Z2", "road_biking", 155, LONG_RIDE), _done("Walk", "walking", 53)],
    }
    return {
        "days": [
            {
                "date": (MONDAY + timedelta(days=offset)).isoformat(),
                "weekday": (MONDAY + timedelta(days=offset)).strftime("%A"),
                "planned": (
                    [{"workoutType": "strength_maintenance", "title": "Dumbbells"}]
                    if offset in {0, 4}
                    else [{"workoutType": "strength_recovery", "title": "Recovery strength"}]
                ),
                "executed": executed.get(offset, []),
            }
            for offset in range(7)
        ]
    }


def _week_ahead() -> dict[str, Any]:
    dumbbells = {"planned": [{"workoutType": "strength_maintenance"}], "executed": []}
    return {
        "trainingWeek": {"days": [dumbbells, dumbbells, dumbbells]},
        "periodisation": {
            "focusWeek": {
                "planWeek": 6,
                "planWeeks": 12,
                "kind": "build",
                "weekOfRun": 2,
                "runWeeks": 3,
            }
        },
    }


def _strength() -> Any:
    """Two dumbbell sessions in the last fortnight and six in the one before, with circuits."""

    def session(days_ago: int, name: str) -> StrengthSession:
        return StrengthSession(
            activity_id=uuid.uuid4(),
            activity_name=name,
            activity_type="strength_training",
            session_date=SUNDAY - timedelta(days=days_ago),
            duration_min=35,
            training_load=12.0,
        )

    return compute_strength_rollup(
        [
            *(session(days, "Dumbbell full body") for days in (2, 6, 15, 17, 19, 21, 23, 25)),
            *(session(days, "Morning circuit") for days in (1, 3, 4, 5, 8, 9, 10, 16, 20)),
        ],
        as_of_date=SUNDAY,
    )


def _warning(*falling: str) -> EarlyWarningResult:
    return EarlyWarningResult(
        status="early_warning" if falling else "ok",
        fired=bool(falling),
        window_start=MONDAY,
        window_end=MONDAY + timedelta(days=4),
        hrv_slope=None,
        sleep_slope=None,
        readiness_slope=None,
        degrading_metrics=list(falling),
    )


def _packet(**changes: Any) -> dict[str, Any]:
    """The parts of the weekly packet the check reads, built by the functions that build it."""

    days = _days()
    reads = {item.day: read for item, read in zip(days, READS, strict=True)}
    cautious = cautious_day_rollup(READS)
    sessions = key_session_rollup(
        [VO2, SWEET_SPOT, LONG_RIDE],
        as_of=SUNDAY,
        training_week=_training_week(),
    )
    nights = [
        AdviceNight(MONDAY + timedelta(days=1), ADVICE_LOAD, FOLLOWED, 83, 58),
        AdviceNight(MONDAY + timedelta(days=2), ADVICE_LOAD, NOT_FOLLOWED, 70, 53),
        AdviceNight(MONDAY + timedelta(days=3), ADVICE_LOAD, NOT_FOLLOWED, 72, 51),
        AdviceNight(MONDAY + timedelta(days=4), ADVICE_LOAD, FOLLOWED, 85, 56),
    ]
    return {
        "personalBaselines": BANDS,
        "weekByMorning": week_by_morning(days, reads, BANDS),
        "rollup": {
            "keySessions": key_session_packet(sessions, each=True),
            "cautiousDays": {"total": cautious.cautious_days, "byCause": cautious.by_cause},
        },
        "strengthBrief": strength_packet(
            _strength(), training_week=_training_week(), week_ahead=_week_ahead()
        ),
        "insights": {"earlyWarning": early_warning_packet(_warning())},
        "tonightAdvice": review_summary(nights),
        "weekAhead": _week_ahead(),
        **changes,
    }


BOTTOM_LINE = "A heavy start cost you the middle of the week, and you had recovered by the weekend."
READINESS_LINE = (
    "Readiness averaged 58 over seven mornings, below your usual 66–84. It fell to 28 on "
    "Thursday and was back to 76 by Sunday."
)
HRV_LINE = (
    "HRV averaged 56 ms, inside your usual range of 54–60 ms, with its low of 50 ms on Thursday."
)
RESTING_LINE = (
    "Resting heart rate averaged 54 bpm, just above your usual 51–53 bpm, and came down from "
    "57 bpm on Thursday to 51 bpm on Sunday."
)
CAUSE_LINE = (
    "Mornings: 3 recovered · 3 some fatigue · 1 still recovering. Training load was off on all "
    "four cautious ones."
)
KEY_LINE = "You did 2 of your 3 key sessions: Tuesday's VO2 and Saturday's long ride."
STRENGTH_LINE = "You did dumbbells on Monday and Friday, and a circuit on Wednesday."
MISSED_LINE = "Thursday's sweet spot was not done; you rode 35 minutes easy that day instead."
ADVICE_LINE = (
    "On the two nights you followed the evening advice, the next mornings averaged a sleep "
    "score of 84 and HRV of 57 ms; on the two you didn't, 71 and 52 ms. That is weak evidence."
)
PLAN_LINE = "The coming week is week 6 of your 12-week plan, the second of three build weeks."
RATE_LINE = "Keep the dumbbells at the three sessions a week your plan asks for next."


def _review(changes: dict[str, str] | None = None) -> str:
    """A review that is right about the week, with any of its lines changed or taken out."""

    lines = {
        text: (changes or {}).get(text, text)
        for text in (
            BOTTOM_LINE,
            READINESS_LINE,
            HRV_LINE,
            RESTING_LINE,
            CAUSE_LINE,
            KEY_LINE,
            STRENGTH_LINE,
            MISSED_LINE,
            ADVICE_LINE,
            PLAN_LINE,
            RATE_LINE,
        )
    }

    def bullets(*names: str) -> str:
        return "\n".join(f"- {lines[name]}" for name in names if lines[name])

    return "\n\n".join(
        [
            f"**Bottom line:** {lines[BOTTOM_LINE]}",
            f"**Trends**\n{bullets(READINESS_LINE, HRV_LINE, RESTING_LINE, CAUSE_LINE)}",
            f"**Wins**\n{bullets(KEY_LINE, STRENGTH_LINE)}",
            f"**Worth watching**\n{bullets(MISSED_LINE, ADVICE_LINE)}",
            f"**Recommendations**\n{bullets(PLAN_LINE, RATE_LINE)}",
        ]
    )


# -- the week, morning by morning --------------------------------------------------------------


def test_every_morning_has_its_readings_its_call_and_what_was_off() -> None:
    week = _packet()["weekByMorning"]

    assert [morning["weekday"] for morning in week["mornings"]] == [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]
    assert week["mornings"][0] == {
        "weekday": "Monday",
        "date": "2026-03-02",
        "call": "recovered",
        "readiness": 82,
        "hrvMs": 61,
        "restingHeartRateBpm": 52,
        "sleepScore": 88,
    }
    # Reasons first, then the two readings that show how his body took it.
    assert week["mornings"][2]["call"] == "still recovering"
    assert week["mornings"][2]["whatWasOff"] == [
        "training load",
        "sleep",
        "HRV",
        "resting heart rate",
    ]
    assert week["mornings"][3]["whatWasOff"] == ["training load", "sleep", "HRV"]


def test_each_measure_has_its_own_range_and_the_run_it_ends_on() -> None:
    measures = {row["measure"]: row for row in _packet()["weekByMorning"]["measures"]}

    readiness = measures["readiness"]
    assert (readiness["average"], readiness["averageSits"]) == (58.1, "below")
    assert readiness["usualRange"] == {"from": 66, "to": 84}
    assert readiness["lowest"] == {"value": 28, "on": ["Thursday"]}
    assert readiness["highest"] == {"value": 82, "on": ["Monday"]}
    assert readiness["latest"] == {"value": 76, "on": "Sunday"}
    # Down on the week, and rising since its low: "kept falling" is what this stops.
    assert readiness["latestRun"] == {
        "direction": "rising",
        "since": "Thursday",
        "from": 28,
        "to": 76,
        "mornings": 4,
    }
    assert measures["HRV"]["averageSits"] == "inside"
    assert measures["resting heart rate"]["averageSits"] == "just above"
    assert measures["resting heart rate"]["latestRun"]["direction"] == "falling"
    assert measures["sleep score"]["usualRange"] == {"from": 74, "to": 88}


def test_a_morning_without_a_reading_or_a_call_is_left_blank() -> None:
    days = [ReviewDay(day=MONDAY), ReviewDay(day=MONDAY + timedelta(days=1), readiness_score=70)]
    week = week_by_morning(days, {}, {})

    assert week["mornings"][0]["readiness"] is None
    assert week["mornings"][0]["call"] is None
    assert "whatWasOff" not in week["mornings"][0]
    [readiness] = week["measures"]
    assert (readiness["mornings"], readiness["usualRange"]) == (1, None)
    assert readiness["latestRun"] is None


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        # A long slide that turned at the end is not a slide.
        ((80, 60, 40, 20, 45), None),
        ((80, 60, 40, 20), ("falling", "Monday", 4)),
        # The level mornings it opens on are not part of the run; one inside it is.
        ((60, 60, 60, 40, 40, 20), ("falling", "Wednesday", 4)),
        # Two mornings are a change, and 14 points over a week is everyday up and down.
        ((50, 50, 80, 20), None),
        ((60, 56, 52, 46), None),
        ((20, 30, 50), ("rising", "Monday", 3)),
        ((50,), None),
        ((), None),
        ((50, 50, 50), None),
    ],
)
def test_a_run_is_only_what_its_last_mornings_bear_out(
    values: tuple[int, ...], expected: tuple[str, str, int] | None
) -> None:
    mornings = [(MONDAY + timedelta(days=i), float(value)) for i, value in enumerate(values)]
    run = latest_run(mornings, floor=READINESS.run_floor)

    if expected is None:
        assert run is None
    else:
        assert run is not None
        assert (run["direction"], run["since"], run["mornings"]) == expected
        assert (run["from"], run["to"]) == (
            values[-expected[2]],
            values[-1],
        )


def test_the_size_a_run_must_reach_for_each_measure() -> None:
    assert [(m.words, m.run_floor) for m in (READINESS, HRV, RESTING_HR, SLEEP_SCORE)] == [
        ("readiness", 15.0),
        ("HRV", 6.0),
        ("resting heart rate", 3.0),
        ("sleep score", 15.0),
    ]


# -- why a morning was cautious ----------------------------------------------------------------


def test_what_was_off_is_in_words_he_knows() -> None:
    assert what_was_off(_read("Green", ("load", ""))) == ()
    assert what_was_off(_read("Amber", ("subjective", ""), ("load", ""))) == (
        "training load",
        "how he felt",
    )
    # A symptom he reported sets a floor of its own; the bike-rest floor is his heart readings.
    assert what_was_off(_read("Red", floor=FLOOR_HARD_WORK_TO_EASY)) == ("a symptom he reported",)
    assert what_was_off(_read("Red", floor=FLOOR_BIKE_REST)) == ("HRV", "resting heart rate")
    assert what_was_off(_read("Red", ("autonomic", "hrv_vs_baseline"), floor=FLOOR_BIKE_REST)) == (
        "HRV",
    )
    # A cautious morning the app kept no cause for says so, whatever graded it.
    assert what_was_off(_read("Amber")) == ("not recorded",)
    assert what_was_off(_read("Amber", engine=None)) == ("not recorded",)


def test_causes_are_counted_by_morning_most_often_first() -> None:
    assert causes_by_morning(READS) == {
        "training load": 4,
        "sleep": 2,
        "HRV": 2,
        "resting heart rate": 1,
    }
    assert list(causes_by_morning(READS)) == ["training load", "sleep", "HRV", "resting heart rate"]
    assert cautious_day_rollup(READS).cautious_days == 4


# -- his key sessions --------------------------------------------------------------------------


def test_an_easy_ride_with_sprints_is_not_a_key_session() -> None:
    easy = PlannedWorkout(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        workout_date=MONDAY,
        version=1,
        title="Easy Z2 with sprints",
        workout_type="bike_endurance",
        status="planned",
        is_active=True,
        planned_duration_min=60,
        intensity_target="60-65% FTP",
        structured_workout=ENDURANCE_WITH_SPRINTS_STRUCTURED,
        source="test",
    )

    assert key_session_kind(easy) is None
    # The daily call still treats its sprints as hard work: that rule has not moved.
    assert classify_planned_workout(easy).is_hard is True


def test_key_sessions_go_by_the_plans_own_type() -> None:
    assert key_session_kind(VO2) == KIND_VO2
    assert key_session_kind(SWEET_SPOT) == KIND_SWEET_SPOT
    assert key_session_kind(LONG_RIDE) == KIND_LONG_RIDE
    assert key_session_kind(_workout(0, "bike_endurance", 60)) is None
    assert key_session_kind(_workout(0, "bike_recovery", 35)) is None
    assert key_session_kind(_workout(0, "strength_maintenance", 35)) is None
    ramp = _workout(0, "bike_threshold", 35, structured_workout={"test": "ramp"})
    assert key_session_kind(ramp) == KIND_TEST


def test_each_key_session_says_what_happened_to_it() -> None:
    skipped = _workout(2, "bike_vo2", 50, "skipped", title="Second VO2")
    todays = _workout(6, "bike_endurance", 120, title="Sunday long")
    to_come = _workout(7, "bike_vo2", 60, title="Next week's VO2")
    rollup = key_session_rollup(
        [to_come, todays, skipped, SWEET_SPOT, LONG_RIDE, VO2],
        as_of=SUNDAY,
        training_week=_training_week(),
    )
    packet = key_session_packet(rollup, each=True)

    assert [
        (
            item["day"],
            item["kind"],
            item["state"],
            item.get("riddenMin"),
            item.get("rodeThatDayMin"),
        )
        for item in packet["sessions"]
    ] == [
        ("Tuesday", "VO2", "done", 53, None),
        ("Wednesday", "VO2", "skipped", None, None),
        ("Thursday", "sweet spot", "not done", None, 35),
        ("Saturday", "long ride", "done", 155, None),
        ("Sunday", "long ride", "not in yet", None, None),
        ("Monday", "VO2", "still to come", None, None),
    ]
    # Today's ride may still come through, and next week's has not been asked of him.
    assert (packet["planned"], packet["completed"]) == (4, 2)
    assert packet["byKind"] == {
        "VO2": {"planned": 2, "completed": 1},
        "sweet spot": {"planned": 1, "completed": 0},
        "long ride": {"planned": 1, "completed": 1},
    }
    assert "sessions" not in key_session_packet(rollup, each=False)


# -- his strength work -------------------------------------------------------------------------


def test_dumbbells_and_circuits_are_never_added_together() -> None:
    packet = _packet()["strengthBrief"]

    assert packet["loaded"] == {
        "lastFourWeeks": 8,
        "lastFortnight": 2,
        "fortnightBefore": 6,
        "perWeekLastFortnight": 1.0,
        "perWeekFortnightBefore": 3.0,
        "daysThisWeek": ["Monday", "Friday"],
        "plannedThisWeek": 2,
        "plannedNextWeek": 3,
    }
    assert packet["circuits"] == {"lastFourWeeks": 9, "daysThisWeek": ["Wednesday"]}
    assert packet["sourceState"] == "tracked_strength_activity_present"
    # The rate and the sentence that counted both have gone.
    assert not {"trend", "trendReason", "sessions4w", "sessionsPerWeek4w"} & set(packet)


def test_without_any_strength_on_record_the_packet_says_so() -> None:
    packet = strength_packet(compute_strength_rollup([], as_of_date=SUNDAY))

    assert packet["sourceState"] == "no_tracked_strength_activity"
    assert "do not describe this as strength training stopped" in packet["zeroInterpretation"]
    assert "daysThisWeek" not in packet["loaded"]


# -- the early warning, the plan's week and the evening advice ---------------------------------


def test_the_early_warning_is_given_in_words() -> None:
    fired = early_warning_packet(_warning("hrv", "readiness"))
    assert (fired["fired"], fired["falling"]) == (True, ["HRV", "readiness"])
    assert (fired["from"], fired["to"]) == ("Monday", "Friday")
    assert early_warning_packet(_warning())["falling"] == []


def test_the_plans_week_is_placed_in_its_own_run() -> None:
    kinds = ["build", "build", "recovery", "Build", "build", "build", "recovery"]
    blocks: list[Any] = [
        PlanBlock(sequence_index=index, block_type=kind) for index, kind in enumerate(kinds, 1)
    ]

    def place(number: int) -> tuple[Any, ...]:
        week = _focus_week(blocks, blocks[number - 1])
        return tuple(
            week[key] for key in ("planWeek", "planWeeks", "kind", "weekOfRun", "runWeeks")
        )

    assert place(1) == (1, 7, "build", 1, 2)
    assert place(3) == (3, 7, "recovery", 1, 1)
    assert place(6) == (6, 7, "build", 3, 3)


# -- the read-back -----------------------------------------------------------------------------


def test_a_review_that_is_right_about_the_week_passes() -> None:
    check = check_review(_packet(), _review(), prompt_text=reviews.SYSTEM_PROMPT)

    assert [(miss.kind, miss.sentence) for miss in check.misses] == []
    assert check.passed is True
    assert check.to_packet() == {"passed": True, "misses": []}


@pytest.mark.parametrize(
    ("line", "wrong", "kind", "fact"),
    [
        (
            READINESS_LINE,
            "Readiness kept falling through the week.",
            MISS_KEPT_MOVING,
            "82 on Monday, 64 on Tuesday",
        ),
        (
            BOTTOM_LINE,
            "Your HRV slid further as the week went on.",
            MISS_KEPT_MOVING,
            "61 on Monday",
        ),
        (
            RESTING_LINE,
            "Resting heart rate crept up across the week.",
            MISS_KEPT_MOVING,
            "52 on Monday",
        ),
        # One measure's low with another's high.
        (
            HRV_LINE,
            "Sleep score averaged 79, inside your usual 66–88.",
            MISS_USUAL_RANGE,
            "74 to 88",
        ),
        (
            HRV_LINE,
            "HRV averaged 56 ms, below your usual range.",
            MISS_RANGE_SIDE,
            "is inside his usual range of 54 to 60",
        ),
        (
            READINESS_LINE,
            "Readiness dropped to 28 on Wednesday.",
            MISS_MORNING_FIGURE,
            "on Wednesday was 31, not 28",
        ),
        (HRV_LINE, "HRV bounced back 14.7 ms.", MISS_UNKNOWN_FIGURES, "no 14.7 ms"),
        (
            RATE_LINE,
            "Your dumbbells are running at about 4.5 sessions a week.",
            MISS_STRENGTH_RATE,
            "2 dumbbell sessions in the last fortnight (1 a week)",
        ),
        (
            STRENGTH_LINE,
            "You did dumbbells on Tuesday and Friday.",
            MISS_STRENGTH_DAYS,
            "dumbbells on Monday and Friday",
        ),
        (
            KEY_LINE,
            "Of 4 key sessions planned, 2 landed.",
            MISS_KEY_SESSIONS,
            "he has done 2 of 3 key sessions",
        ),
        (
            KEY_LINE,
            "You did both of this week's threshold-type sessions.",
            MISS_KEY_SESSIONS,
            'there is no "threshold-type" session',
        ),
        (MISSED_LINE, "", MISS_KEY_SESSION_MISSED, "though he rode 35 minutes that day"),
        (
            BOTTOM_LINE,
            "Nothing on record explains the dip in the middle of the week.",
            MISS_CAUSE_DENIED,
            "training load on 4",
        ),
        (
            CAUSE_LINE,
            "The four cautious mornings aren't explained by any illness or travel.",
            MISS_CAUSE_DENIED,
            "training load on 4",
        ),
        (
            CAUSE_LINE,
            "Mornings: 3 recovered · 3 some fatigue · 1 still recovering.",
            MISS_CAUSE_LEFT_OUT,
            "training load on 4",
        ),
        (
            READINESS_LINE,
            "An early warning is showing in your readiness.",
            MISS_EARLY_WARNING,
            "no early warning has fired",
        ),
        (
            PLAN_LINE,
            "The coming week is week 6 of your build block.",
            MISS_PLAN_WEEK,
            "week 6 of his 12-week plan, and week 2 of 3 of its build run",
        ),
        (
            ADVICE_LINE,
            "On the nights you followed the evening advice, HRV was about 5 ms higher the next "
            "morning, which is weak evidence.",
            MISS_ADVICE_DIFFERENCE,
            "nights he did it: 2 nights, next morning averaging sleep score 84 and HRV 57",
        ),
        (
            PLAN_LINE,
            "The coming week shows no divergence from the plan.",
            MISS_WORDING,
            "without these words: divergence",
        ),
        (
            CAUSE_LINE,
            "Three green mornings; training load was off on the other four.",
            MISS_WORDING,
            "without these words: green",
        ),
        (
            PLAN_LINE,
            "Tuesday's spin is not a key session by plan type.",
            MISS_WORDING,
            "without these words: by plan type",
        ),
        # The room is named, but it is his readiness that is said to have no cause.
        (
            BOTTOM_LINE,
            "Your bedroom was cool, and nothing on record explains the dip in readiness.",
            MISS_CAUSE_DENIED,
            "training load on 4",
        ),
        (
            READINESS_LINE,
            "His readiness averaged 58 over seven mornings, below his usual 66–84.",
            MISS_THIRD_PERSON,
            'say "you" or "your"',
        ),
    ],
)
def test_each_claim_the_week_does_not_bear_out_is_found(
    line: str, wrong: str, kind: str, fact: str
) -> None:
    check = check_review(_packet(), _review({line: wrong}), prompt_text=reviews.SYSTEM_PROMPT)

    assert check.kinds == (kind,), [(miss.kind, miss.sentence) for miss in check.misses]
    [miss] = check.misses
    # The repair is told the facts to use, taken from the packet.
    assert fact in miss.ask
    assert miss.sentence is None or miss.sentence in _review({line: wrong})


@pytest.mark.parametrize(
    "sentence",
    [
        "Readiness has climbed steadily since Thursday, from 28 to 76.",
        "Your resting heart rate kept coming down from Thursday.",
        "HRV dropped from 61 ms on Monday to 50 ms on Thursday, then came back.",
        "If readiness keeps sliding next week, ease Tuesday's VO2.",
        "Watch whether your HRV keeps falling after the long ride.",
        "Readiness did not keep falling: it turned on Thursday.",
        "Nothing stands out as unexplained.",
        "With the load counted, nothing left in this week's recovery numbers is unexplained.",
        "Sleep score averaged 79, inside your usual range.",
        "Sleep fell to 62 on Wednesday and was up to 90 by Sunday.",
        "Readiness of 28 on Thursday was well below your usual range.",
        "Circuits kept you moving once this week.",
        "You lifted twice this week, on Monday and Friday, as planned.",
        "You are lifting about once a week now, down from three a week the fortnight before.",
        "Next week your plan has dumbbells on Tuesday, Thursday and Saturday.",
        "Both VO2 and long-ride work got done.",
        "Keep the evening before Tuesday's VO2 quiet.",
        "Next week holds one VO2 and one sweet spot, 53 and 100 minutes.",
        "Aim for bed by 22:45 on Monday.",
        "Your blood pressure of 124/78 mmHg on Tuesday was fine.",
        "This is the second week of the build block, week 2 of the run.",
        "There are no early signs of illness in your answers.",
        "The bedroom ran warm on 3 nights, and nothing on record explains that one.",
    ],
)
def test_right_and_careful_sentences_raise_no_alarm(sentence: str) -> None:
    review = _review({RATE_LINE: sentence})
    check = check_review(_packet(), review, prompt_text=reviews.SYSTEM_PROMPT)

    assert [(miss.kind, miss.sentence) for miss in check.misses] == []


def test_a_fired_early_warning_must_be_said() -> None:
    fired = _packet(
        insights={"earlyWarning": early_warning_packet(_warning("hrv", "readiness"))},
    )
    [miss] = check_review(fired, _review()).misses
    assert (miss.kind, miss.sentence) == (MISS_EARLY_WARNING, None)
    assert "his HRV and readiness trended down together from Monday to Friday" in miss.ask

    said = _review(
        {MISSED_LINE: f"{MISSED_LINE} An early warning fired: HRV and readiness fell together."}
    )
    assert check_review(fired, said).passed


#: As ``reviews.symptom_hold`` stores them: a no-training floor, and a follow-up of its own.
FLOOR_HOLD = {
    "kind": HOLD_FLOOR,
    "openFollowUps": ["fever"],
    "reason": plain_floor_reason(SYMPTOM_FLOORS[SYMPTOMS_FEVER_ACHES].reason),
    "planLine": SYMPTOM_FLOORS[SYMPTOMS_FEVER_ACHES].plan_line,
}
FOLLOW_UP_HOLD = {"kind": HOLD_FOLLOW_UP, "openFollowUps": ["fever"], "reason": None}
WAITS_LINE = "Every session next week waits until the fever has gone: no training of any kind."


def _symptom_misses(hold: dict[str, Any], line: str) -> list[tuple[str | None, str]]:
    review = _review({RATE_LINE: line})
    misses = check_review(_packet(symptomHold=hold), review).misses
    assert {miss.kind for miss in misses} <= {MISS_SYMPTOM_HOLD}, misses
    return [(miss.sentence, miss.ask) for miss in misses]


def test_a_symptom_that_still_holds_is_never_left_out_of_the_week_ahead() -> None:
    [(sentence, ask)] = _symptom_misses(FLOOR_HOLD, RATE_LINE)
    assert sentence is None
    assert "no training of any kind until the symptoms have gone" in ask
    # A follow-up with no words of its own still says what it allows.
    [(sentence, ask)] = _symptom_misses(FOLLOW_UP_HOLD, RATE_LINE)
    assert sentence is None and "riding stays easy until he says so" in ask

    assert _symptom_misses(FLOOR_HOLD, WAITS_LINE) == []
    # Naming the fever in passing is not saying that his training waits on it.
    passing = "Once the fever clears, ease the dumbbells back, and hold off pushing until then."
    assert [sentence for sentence, _ in _symptom_misses(FLOOR_HOLD, passing)] == [None]
    # With nothing holding, nothing is asked for.
    assert check_review(_packet(symptomHold=None), _review()).passed


@pytest.mark.parametrize(
    "softer",
    [
        "Home asks each morning until you say it has gone, and training stays easy until then.",
        "Keep your riding easy while the fever holds.",
        "Easy rides only until the fever clears.",
    ],
)
def test_no_training_is_never_softened_to_easy_riding(softer: str) -> None:
    [(sentence, ask)] = _symptom_misses(FLOOR_HOLD, f"{WAITS_LINE} {softer}")
    assert sentence == softer
    assert "no training of any kind until the symptoms have gone" in ask
    # Riding easy is exactly what an open follow-up with no floor allows.
    assert _symptom_misses(FOLLOW_UP_HOLD, f"{WAITS_LINE} {softer}") == []


@pytest.mark.parametrize(
    "fair",
    [
        "Once the fever has gone, keep it easy for a few days before anything hard.",
        "No training until the symptoms have gone, then stay with easy rides only.",
        "That means no riding until the fever clears, not even easy spins for now.",
        "Next week is a recovery week, so its lighter rides are by design.",
    ],
)
def test_what_follows_a_floor_may_be_easy(fair: str) -> None:
    assert _symptom_misses(FLOOR_HOLD, f"{WAITS_LINE} {fair}") == []


def test_a_ride_not_in_yet_is_neither_missed_nor_counted_against_him() -> None:
    todays = _workout(6, "bike_endurance", 120, title="Sunday long")
    sessions = key_session_rollup(
        [VO2, SWEET_SPOT, LONG_RIDE, todays], as_of=SUNDAY, training_week=_training_week()
    )
    packet = _packet()
    packet["rollup"]["keySessions"] = key_session_packet(sessions, each=True)

    assert check_review(packet, _review()).passed
    counted = _review(
        {KEY_LINE: "You did 2 of the week's 4 key sessions, and Sunday's long ride is not in yet."}
    )
    assert check_review(packet, counted).passed


def test_two_too_few_nights_to_compare_give_only_the_counts() -> None:
    packet = _packet(
        tonightAdvice=review_summary(
            [
                AdviceNight(MONDAY, ADVICE_LOAD, FOLLOWED, 83, 58),
                AdviceNight(MONDAY + timedelta(days=1), ADVICE_LOAD, NOT_FOLLOWED, 70, 53),
            ]
        )
    )
    review = _review({ADVICE_LINE: "HRV was 5 ms higher after the night you took the advice."})
    [miss] = check_review(packet, review).misses

    assert miss.kind == MISS_ADVICE_DIFFERENCE
    assert "given on 2 nights and he did it on 1, too few to compare" in miss.ask


def test_a_review_written_from_an_older_packet_is_not_judged_on_what_it_never_had() -> None:
    """The stored reviews before this batch: no mornings, no session list, no loaded days."""

    old = {"rollup": {"keySessions": {"planned": 3, "completed": 2, "byKind": {}}}}
    assert check_review(old, _review()).passed
    assert check_review({}, _review()).passed


# -- the one repair ----------------------------------------------------------------------------

WRONG = _review({READINESS_LINE: "Readiness kept falling through the week."})
MENDED = _review({READINESS_LINE: "Readiness fell to 28 on Thursday and was back to 76 by Sunday."})


def _reply(text: str, asked: list[tuple[str, str]] | None = None) -> Callable[..., Any]:
    async def call(system_prompt: str, user_prompt: str) -> str:
        if asked is not None:
            asked.append((system_prompt, user_prompt))
        return text

    return call


@pytest.mark.asyncio
async def test_a_review_with_nothing_wrong_is_never_sent_back() -> None:
    asked: list[tuple[str, str]] = []
    review, record = await repair_review(_packet(), _review(), call=_reply("", asked))

    assert (review, record, asked) == (_review(), {"attempted": False}, [])


@pytest.mark.asyncio
async def test_one_call_is_given_the_sentence_and_the_facts_and_its_repair_is_kept() -> None:
    asked: list[tuple[str, str]] = []
    review, record = await repair_review(_packet(), WRONG, call=_reply(MENDED, asked))

    assert review == MENDED
    assert (record["outcome"], record["missesLeft"]) == (OUTCOME_REPAIRED, [])
    [(system_prompt, user_prompt)] = asked
    assert "take any figure you add from the change itself" in system_prompt
    assert 'In the sentence "Readiness kept falling through the week."' in user_prompt
    assert "28 on Thursday, 55 on Friday, 71 on Saturday, 76 on Sunday" in user_prompt
    assert user_prompt.endswith(WRONG)


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (WRONG, "nothingCleared"),
        ("", "empty"),
        (
            _review(
                {
                    READINESS_LINE: "Readiness came back.",
                    KEY_LINE: "Of 4 key sessions planned, 2 landed.",
                }
            ),
            "newMisses",
        ),
        (MENDED.replace("back to 76", "back to 77"), "newFigures"),
        (MENDED.replace("**Wins**", "**Highlights**"), "headingsChanged"),
        (MENDED.replace("**Bottom line:**", "In short:"), "bottomLineLost"),
        (
            MENDED.replace(HRV_LINE, "HRV was fine.").replace(PLAN_LINE, "On to the next week."),
            "restChanged",
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_repair_that_is_no_better_or_goes_further_is_not_kept(
    reply: str, reason: str
) -> None:
    review, record = await repair_review(_packet(), WRONG, call=_reply(reply))

    assert review == WRONG
    assert record["outcome"] == OUTCOME_REJECTED
    assert reason in record["failed"]


@pytest.mark.asyncio
async def test_a_review_that_calls_him_he_is_turned_round_in_one_ask() -> None:
    of_him = {
        READINESS_LINE: "His readiness averaged 58, below his usual 66–84.",
        KEY_LINE: "He did 2 of his 3 key sessions: Tuesday's VO2 and Saturday's long ride.",
        STRENGTH_LINE: "He did dumbbells on Monday and Friday, and a circuit on Wednesday.",
    }
    to_him = {
        READINESS_LINE: "Your readiness averaged 58, below your usual 66–84.",
        KEY_LINE: KEY_LINE,
        STRENGTH_LINE: STRENGTH_LINE,
    }
    asked: list[tuple[str, str]] = []
    review, record = await repair_review(
        _packet(), _review(of_him), call=_reply(_review(to_him), asked)
    )

    assert review == _review(to_him)
    assert record["outcome"] == OUTCOME_REPAIRED
    assert [miss["kind"] for miss in record["misses"]] == [MISS_THIRD_PERSON] * 3
    [(_, user_prompt)] = asked
    assert user_prompt.count("Wherever a sentence calls him") == 1


@pytest.mark.asyncio
async def test_a_claim_put_right_is_kept_even_with_a_slip_in_the_words() -> None:
    slipped = MENDED.replace("Readiness fell", "His readiness fell")
    review, record = await repair_review(_packet(), WRONG, call=_reply(slipped))

    assert review == slipped
    # What it left is stored, and Craig hears of it.
    assert (record["outcome"], record["missesLeft"]) == (OUTCOME_REPAIRED, [MISS_THIRD_PERSON])
    assert read_back(_packet(), slipped)[1] == (MISS_THIRD_PERSON,)

    # But no wrong word is worth a new wrong claim.
    worded = _review({READINESS_LINE: "Readiness: 1 red morning."})
    review, record = await repair_review(_packet(), worded, call=_reply(WRONG))
    assert (review, record["outcome"]) == (worded, OUTCOME_REJECTED)


@pytest.mark.asyncio
async def test_a_failed_call_or_a_broken_check_leaves_the_review_as_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuses(_system: str, _user: str) -> str:
        raise RuntimeError("no credit")

    review, record = await repair_review(_packet(), WRONG, call=refuses)
    assert (review, record["outcome"], record["error"]) == (WRONG, OUTCOME_ERROR, "RuntimeError")

    malformed = {"weekByMorning": {"measures": [{"measure": "readiness", "average": "none"}]}}
    said = "Readiness was below your usual range."
    review, record = await repair_review(malformed, said, call=_reply(""))
    assert review == said

    def breaks(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("a shape it does not know")

    monkeypatch.setattr(review_check, "check_review", breaks)
    review, record = await repair_review(_packet(), WRONG, call=_reply(MENDED))
    assert (review, record["outcome"], record["error"]) == (WRONG, OUTCOME_ERROR, "ValueError")
    # And Craig hears that nothing is known about this review.
    assert read_back(_packet(), WRONG) == (
        {"passed": None, "error": "ValueError"},
        (MISS_CHECK_FAILED,),
    )


# -- the prompt --------------------------------------------------------------------------------


def test_the_review_is_told_how_to_read_the_week_and_the_version_moved() -> None:
    prompt = " ".join(reviews.SYSTEM_PROMPT.split())

    assert reviews.PROMPT_VERSION == "reviews-v18-2026-12-28"
    assert reviews.PACKET_VERSION == 5
    for rule in (
        reviews.REVIEW_WEEK_RULE,
        reviews.REVIEW_CAUSES_RULE,
        reviews.REVIEW_KEY_SESSIONS_RULE,
        reviews.REVIEW_STRENGTH_RULE,
        reviews.REVIEW_EARLY_WARNING_RULE,
        reviews.REVIEW_SYMPTOM_FLOOR_RULE,
    ):
        assert reviews.SYSTEM_PROMPT.count(rule) == 1
    assert "Say a measure kept falling or kept rising only when its latestRun says so" in prompt
    assert "Never write that nothing on record explains a reading or a morning" in prompt
    # The rule shared with the brief allows a dip "nothing on record covers" to be raised.
    assert "raise the dip by what was off, never by saying that no holiday" in prompt
    assert "never call planWeek a week of the block" in prompt
    assert 'the review never calls him "he", "his" or "Mark"' in prompt
    assert "never write that training or riding stays easy or light until then" in prompt
    # What the review used to be told, and told him.
    assert "Duration column" not in prompt
    assert "threshold-type and long rides" not in prompt
    # The rule the morning brief has with one line more (Batch 425) has not moved.
    assert reviews.SYSTEM_PROMPT.count(KNOWN_DISRUPTION_RULE) == 1


# -- on Postgres -------------------------------------------------------------------------------


class _Writer:
    """The review model, faked: it writes what it is given."""

    def __init__(self, markdown: str) -> None:
        self.markdown = markdown

    async def generate(
        self, *, context_packet: dict[str, Any], user_prompt: str
    ) -> ClaudeReviewResult:
        return ClaudeReviewResult(
            output_markdown=self.markdown, raw_response={"id": "fake"}, model_name="fake"
        )


async def _seed(session: AsyncSession) -> Profile:
    """The invented week in the database: mornings, their reads, the plan and what he did."""

    player = Profile(
        id=uuid.uuid4(),
        display_name="Weekly Review",
        role=UserRole.admin,
        timezone="Europe/London",
        is_active=True,
    )
    session.add(player)
    await session.flush()
    for offset, ((readiness, hrv, resting, sleep), read) in enumerate(
        zip(MORNINGS, READS, strict=True)
    ):
        day = MONDAY + timedelta(days=offset)
        at = datetime.combine(day, datetime.min.time()) + timedelta(hours=7)
        session.add(
            DailyMetric(
                user_id=player.id,
                calendar_date=day,
                recorded_at_utc=at,
                readiness_score=readiness,
                hrv_last_night_avg_ms=hrv,
                resting_heart_rate_bpm=resting,
            )
        )
        session.add(Sleep(user_id=player.id, calendar_date=day, score=sleep, duration_sec=27000))
        session.add(
            Analysis(
                user_id=player.id,
                analysis_type="morning",
                subject_date=day,
                generated_at_utc=at,
                prompt_version="test",
                verdict=read.verdict,
                context_packet={
                    "verdict": {"engine": "graded", "graded": {"domains": read.domains}}
                },
                output_markdown="",
                raw_response={},
            )
        )
    for metric_key, band in BANDS.items():
        session.add(
            MetricBaseline(
                user_id=player.id,
                metric_key=metric_key,
                metric_label=metric_key,
                source="test",
                window_start_date=MONDAY - timedelta(days=84),
                window_end_date=MONDAY,
                sample_count=84,
                excluded_sample_count=0,
                mean_value=band["median"],
                median_value=band["median"],
                # A quartile is interpolated; he is given the whole numbers inside it.
                lower_quartile_value=band["lowerQuartile"] - 0.25,
                upper_quartile_value=band["upperQuartile"] + 0.25,
                raw_payload={},
            )
        )
    session.add(
        KnowledgeBase(
            user_id=player.id,
            section="data_quality_rules",
            version=1,
            is_active=True,
            source="test",
            content={
                "rules": [
                    {"id": "no_lr_balance", "summary": "Ignore left/right power balance."},
                    {"id": "ignore_excel_duration", "summary": "Ignore the Duration column."},
                ]
            },
        )
    )
    planned = [(VO2, "VO2"), (SWEET_SPOT, "Sweet Spot"), (LONG_RIDE, "Long Z2")]
    for workout, title in planned:
        session.add(
            PlannedWorkout(
                user_id=player.id,
                workout_date=workout.workout_date,
                version=1,
                title=title,
                workout_type=workout.workout_type,
                status=workout.status,
                is_active=True,
                planned_duration_min=workout.planned_duration_min,
            )
        )
    for offset, name, kind, minutes in (
        (0, "Dumbbell full body", "strength_training", 35),
        (2, "Morning circuit", "strength_training", 9),
        (3, "Easy spin", "indoor_cycling", 35),
    ):
        session.add(
            Activity(
                user_id=player.id,
                garmin_activity_id=90_000 + offset,
                activity_name=name,
                activity_type=kind,
                start_utc=datetime.combine(MONDAY + timedelta(days=offset), datetime.min.time())
                + timedelta(hours=17),
                duration_sec=minutes * 60,
                training_load=20.0,
                exclude_from_recovery=kind == "strength_training",
            )
        )
    await session.commit()
    return player


@pytest.mark.asyncio
async def test_on_postgres_the_weekly_packet_holds_the_week_itself(
    db_conn: AsyncConnection,
) -> None:
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _seed(session)
        service = ReviewService(session)
        weekly = (await service.preview(player, "weekly", as_of=SUNDAY)).packet
        monthly = (await service.preview(player, "monthly", as_of=SUNDAY)).packet

    week = weekly["weekByMorning"]
    assert [
        (morning["readiness"], morning["hrvMs"], morning["restingHeartRateBpm"])
        for morning in week["mornings"]
    ] == [(row[0], row[1], row[2]) for row in MORNINGS]
    assert week["mornings"][2]["whatWasOff"] == [
        "training load",
        "sleep",
        "HRV",
        "resting heart rate",
    ]
    ranges = {row["measure"]: row["usualRange"] for row in week["measures"]}
    assert ranges["readiness"] == {"from": 66, "to": 84}
    assert ranges["HRV"] == {"from": 54, "to": 60}
    # Three mornings against four was told as a slide through the week: a weekly review no
    # longer gets it, and a monthly one, whose halves are a fortnight each, still does.
    for name in ("sleep", "recovery"):
        assert not {"trend", "trendEvidence"} & set(weekly["rollup"][name])
        assert {"trend", "trendEvidence"} <= set(monthly["rollup"][name])
    assert monthly["weekByMorning"] is None
    assert "sessions" not in monthly["rollup"]["keySessions"]

    sessions = weekly["rollup"]["keySessions"]
    assert (sessions["planned"], sessions["completed"]) == (3, 2)
    [sweet_spot] = [item for item in sessions["sessions"] if item["kind"] == "sweet spot"]
    assert (sweet_spot["state"], sweet_spot["rodeThatDayMin"]) == ("not done", 35)
    assert weekly["rollup"]["cautiousDays"]["byCause"]["training load"] == 4
    assert weekly["strengthBrief"]["loaded"]["daysThisWeek"] == ["Monday"]
    assert weekly["strengthBrief"]["circuits"]["daysThisWeek"] == ["Wednesday"]
    # The note about an old spreadsheet's column is not sent, and the others still are.
    assert [rule["id"] for rule in weekly["dataQualityGuardrails"]] == ["no_lr_balance"]


@pytest.mark.asyncio
async def test_on_postgres_the_reviews_screen_still_shows_how_the_halves_compared(
    db_conn: AsyncConnection,
) -> None:
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _seed(session)
        preview = await ReviewService(session).preview(player, "weekly", as_of=SUNDAY)

    shown = reviews.rollup_packet(preview.rollup)
    for name in ("sleep", "recovery"):
        assert {"trend", "trendEvidence"} <= set(shown[name])


#: A review of the seeded week, right but for one line and another nobody can mend.
SEEDED = (
    "**Bottom line:** You turned a heavy start round by the weekend.\n\n"
    "**Trends**\n"
    "- {readiness}\n"
    "- Training load was off on all four cautious mornings.\n\n"
    "**Wins**\n"
    "- You did 2 of your 3 key sessions.\n\n"
    "**Worth watching**\n"
    "- Thursday's sweet spot was not done.\n\n"
    "**Recommendations**\n"
    "- {last}\n"
)
SEEDED_WRONG = "Readiness kept falling through the week."
SEEDED_RIGHT = "Readiness fell to 28 on Thursday and was back to 76 by Sunday."
PLAIN = "Keep Tuesday's VO2 as it is."
COLOUR = "Three green mornings is a fair week."


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    raised: list[dict[str, Any]] = []

    def _alert(_logger: Any, event: str, *, kind: str, **fields: Any) -> None:
        raised.append({"event": event, "kind": kind, **fields})

    monkeypatch.setattr(reviews, "admin_alert", _alert)
    return raised


@pytest.mark.asyncio
async def test_on_postgres_a_wrong_claim_is_mended_before_the_review_is_stored(
    db_conn: AsyncConnection, alerts: list[dict[str, Any]]
) -> None:
    wrong = SEEDED.format(readiness=SEEDED_WRONG, last=PLAIN)
    right = SEEDED.format(readiness=SEEDED_RIGHT, last=PLAIN)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _seed(session)
        result = await ReviewService(session).run(
            player, "weekly", as_of=SUNDAY, client=_Writer(wrong), repair_call=_reply(right)
        )

    stored = result.review
    assert stored.output_markdown == right.strip()
    assert stored.raw_response["plainWordsRepair"]["outcome"] == OUTCOME_REPAIRED
    assert stored.raw_response[REVIEW_CHECK_KEY] == {"passed": True, "misses": []}
    assert alerts == []


@pytest.mark.asyncio
async def test_on_postgres_what_is_left_reaches_craig_and_the_review_still_goes_out(
    db_conn: AsyncConnection, alerts: list[dict[str, Any]]
) -> None:
    wrong = SEEDED.format(readiness=SEEDED_WRONG, last=COLOUR)
    half = SEEDED.format(readiness=SEEDED_RIGHT, last=COLOUR)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _seed(session)
        result = await ReviewService(session).run(
            player, "weekly", as_of=SUNDAY, client=_Writer(wrong), repair_call=_reply(half)
        )

    assert result.generated is True
    assert result.review.output_markdown == half.strip()
    check = result.review.raw_response[REVIEW_CHECK_KEY]
    assert check == {"passed": False, "misses": [{"kind": MISS_WORDING, "sentence": COLOUR}]}
    [alert] = alerts
    assert (alert["event"], alert["kind"]) == ("weekly_review_check_missed", KIND_BRIEF_CHECK)
    assert (alert["artifact"], alert["misses"]) == ("weekly_review", [MISS_WORDING])


@pytest.mark.asyncio
async def test_on_postgres_a_broken_check_never_holds_the_review_up(
    db_conn: AsyncConnection, alerts: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def breaks(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("a shape it does not know")

    monkeypatch.setattr(review_check, "check_review", breaks)
    written = SEEDED.format(readiness=SEEDED_WRONG, last=PLAIN)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _seed(session)
        result = await ReviewService(session).run(
            player, "weekly", as_of=SUNDAY, client=_Writer(written), repair_call=_reply("")
        )

    assert result.review.output_markdown == written
    assert result.review.raw_response[REVIEW_CHECK_KEY] == {"passed": None, "error": "ValueError"}
    [alert] = alerts
    assert alert["misses"] == [MISS_CHECK_FAILED]


@pytest.mark.asyncio
async def test_on_postgres_a_monthly_review_keeps_only_its_word_repair(
    db_conn: AsyncConnection, alerts: list[dict[str, Any]]
) -> None:
    written = SEEDED.format(readiness=SEEDED_WRONG, last=PLAIN)
    asked: list[tuple[str, str]] = []
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _seed(session)
        result = await ReviewService(session).run(
            player, "monthly", as_of=SUNDAY, client=_Writer(written), repair_call=_reply("", asked)
        )

    assert result.review.output_markdown == written
    assert REVIEW_CHECK_KEY not in result.review.raw_response
    assert (asked, alerts) == ([], [])

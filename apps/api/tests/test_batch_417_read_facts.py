"""Batch 417 — the reads after exercise get their facts right.

Seven faults in two reads: good facts misread, sums left to the model, one misleading fact of
the app's own, and a worry about the plan that reached nobody unless the nightly review filed
it. The app now works the sums out, labels the facts, and holds the finished read against
them. The check only removes, or uses a label or figure the app already has.

Every date, name, note and figure here is invented.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src.models.operations import ImprovementItem
from src.services import improvement_items, read_fact_check
from src.services.daily_loop import DailyLoopService
from src.services.plan_worry import worries_about_plan
from src.services.post_strength_analysis import PROMPT_VERSION as STRENGTH_VERSION
from src.services.post_strength_analysis import _consistency_packet
from src.services.post_workout_analysis import PROMPT_VERSION as RIDE_VERSION
from src.services.post_workout_analysis import ClaudeGenerationResult, PostWorkoutAnalysisService
from src.services.read_fact_check import check_read_facts
from src.services.ride_read_facts import next_hard_ride, ride_prompt_view, this_morning
from src.services.strength_brief import StrengthBriefResult, WindowStats
from tests.test_batch_414_day_sessions import _ride, _row, _seed
from tests.test_batch_414_ride_read import _morning as _stored_morning
from tests.test_batch_414_ride_read_facts import _hard, _reading

DAY = date(2032, 6, 15)

THIS_MORNING: dict[str, Any] = {
    "call": "Take the edge off. Some fatigue. Ride it with the hard efforts eased.",
    "why": ["One thing is clearly off: your HRV has been below your usual this week."],
    "outsideHisUsualRange": [
        "The last 7 nights. 7-day average HRV: 52 ms, against your usual 60 ms and below your "
        "usual range of 56–64 ms.",
        "Last night. Body Battery charge: 41, against your usual 55 and below your usual range "
        "of 50–60.",
    ],
    "insideHisUsualRange": [
        "This morning. Training readiness: 71, against your usual 74 and inside your usual range "
        "of 65–80.",
        "This morning. Resting heart rate: 51 bpm, against your usual 50 bpm and inside your "
        "usual range of 48–53 bpm.",
    ],
}


def _effort(
    peak: float, held: float, *, target: int = 90, seconds: int = 40, label: str = "Effort"
) -> dict[str, Any]:
    return {
        "label": label,
        "role": "work",
        "durationSec": seconds,
        "plannedSec": seconds,
        "recordedSec": seconds,
        "targetPctFtpLow": target,
        "targetPctFtpHigh": target,
        "avgPowerWatts": held,
        "pctFtp": round(held / 200 * 100, 1),
        "maxPowerWatts": peak,
        "peakPctFtp": round(peak / 200 * 100, 1),
    }


EFFORTS = [
    _effort(162, 158, target=80, label="Primer"),
    _effort(184, 176),
    _effort(188, 175),
    _effort(193, 179),
]


def _packet(**overrides: Any) -> dict[str, Any]:
    packet: dict[str, Any] = {
        "packetType": "post_workout_analysis",
        "subjectDate": "2032-06-15",
        "generatedAtUtc": "2032-06-15T13:05:00Z",
        "profile": {"timezone": "Europe/London"},
        "activity": {
            "activityName": "A ride",
            "startUtc": "2032-06-15T10:00:00Z",
            "endUtc": "2032-06-15T11:00:00Z",
        },
        "thisMorning": THIS_MORNING,
        "nextHardRide": {
            "session": "Sweet Spot",
            "day": "Thursday 17 Jun",
            "nightsBefore": "2: tonight and Wednesday night",
        },
        "intervals": EFFORTS,
        "execution": {"hasPlan": True},
    }
    packet.update(overrides)
    return packet


def _checked(said: str, **overrides: Any) -> str:
    return check_read_facts(said, _packet(**overrides))[0]


# -- 1: the week's HRV is not this morning's --------------------------------------------------


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "Two numbers were off on waking (HRV of 52ms, under your 60), so take care.",
            "Two numbers were off on waking (7-day average HRV of 52ms, under your 60), so take "
            "care.",
        ),
        ("Your HRV was 52 ms this morning.", "Your 7-day average HRV was 52 ms this morning."),
        ("- **HRV**: 52 ms, down on usual.", "- **7-day average HRV**: 52 ms, down on usual."),
        ("HRV (52 vs your usual 60) is low.", "7-day average HRV (52 vs your usual 60) is low."),
        (
            'With HRV at 52 ms, and as you noted feeling flat, it was a "some fatigue" morning.',
            "With 7-day average HRV at 52 ms, and as you noted feeling flat, it was a "
            '"some fatigue" morning.',
        ),
    ],
)
def test_the_week_s_hrv_is_called_what_it_is(said: str, now: str) -> None:
    text, record = check_read_facts(said, _packet())
    assert text == now
    assert [item["check"] for item in record] == ["weekHrv"]


@pytest.mark.parametrize(
    "said",
    [
        "Your 7-day average HRV is 52 ms, below your usual.",
        "HRV has averaged 52 ms this week.",
        "Your note says your watch gave an overnight HRV of 52 ms.",
        "HRV was 47 ms.",
        'You wrote "my HRV is 52 ms" in your note.',
        'The question was "is HRV 52 ms low?" and it is.',
        "Keep an eye on HRV, and ride for 52 minutes.",
    ],
)
def test_an_hrv_that_is_labelled_or_is_another_figure_is_left(said: str) -> None:
    assert check_read_facts(said, _packet()) == (said, [])


# -- 2: a reading inside his usual range is no reason ---------------------------------------------


def test_the_morning_s_readings_come_in_two_lists() -> None:
    packet = {
        "metricsVsBaselines": [
            _reading(
                "readiness_score",
                "Training readiness",
                71,
                baselineMedian=74,
                lowerQuartile=65,
                upperQuartile=80,
            ),
            _reading(
                "body_battery_charge",
                "Body Battery charge",
                41,
                baselineMedian=55,
                lowerQuartile=50,
                upperQuartile=60,
            ),
            _reading("body_battery_drain", "Body Battery drain", 60, baselineMedian=55),
        ]
    }
    assert this_morning(packet) == {
        "outsideHisUsualRange": [
            "Last night. Body Battery charge: 41, against your usual 55 and below your usual "
            "range of 50–60."
        ],
        "insideHisUsualRange": [
            "This morning. Training readiness: 71, against your usual 74 and inside your usual "
            "range of 65–80."
        ],
        "notCompared": ["Yesterday. Body Battery drain: 60, against your usual 55."],
    }


def test_a_reading_inside_his_usual_range_leaves_the_reasons() -> None:
    said = (
        "You eased it for good reasons (7-day average HRV of 52 ms, under your 60, readiness "
        "of 71 against 74, and a Body Battery charge of 41)."
    )
    text, record = check_read_facts(said, _packet())
    assert text == (
        "You eased it for good reasons (7-day average HRV of 52 ms, under your 60, and a "
        "Body Battery charge of 41)."
    )
    assert [item["check"] for item in record] == ["insideRangeReason"]


@pytest.mark.parametrize(
    "said",
    [
        # Said to be inside it, which is so.
        "Easing was right (Body Battery charge 41, training readiness 71, inside your usual "
        "range).",
        # Nothing outside his usual range beside it.
        "Easing was right (training readiness 71, resting heart rate 51 bpm).",
        # Not a reason for easing.
        "The morning's numbers (Body Battery charge 41, training readiness 71) are on Home.",
        # Something the check does not know is never taken out with it.
        "Easing was right (Body Battery charge 41, a poor night).",
    ],
)
def test_a_reading_that_is_not_given_as_a_reason_is_left(said: str) -> None:
    assert check_read_facts(said, _packet()) == (said, [])


def test_a_reading_the_call_itself_rests_on_is_never_taken_out() -> None:
    """Readiness can count against a morning and still sit inside his usual range."""

    said = "Easing was right (Body Battery charge 41, training readiness 71)."
    morning = {**THIS_MORNING, "why": ["Your training readiness is poor."]}
    assert check_read_facts(said, _packet(thisMorning=morning)) == (said, [])


# -- 3: how long since the ride ended ------------------------------------------------------------


def test_the_model_is_told_how_long_ago_the_ride_ended() -> None:
    assert ride_prompt_view(_packet())["sinceTheRide"] == {
        "rideEnded": "12:00",
        "readWritten": "14:05",
        "time": "2 h 5 min",
        "firstHourAfterTheRide": "passed",
    }
    soon = _packet(generatedAtUtc="2032-06-15T11:20:00Z")
    assert ride_prompt_view(soon)["sinceTheRide"]["time"] == "20 min"
    assert ride_prompt_view(soon)["sinceTheRide"]["firstHourAfterTheRide"] == "not over yet"


@pytest.mark.parametrize(
    "activity",
    [{"activityName": "A ride"}, {"activityName": "A", "endUtc": "2032-06-15T14:00:00Z"}],
)
def test_a_ride_with_no_end_or_one_after_the_read_says_nothing_of_it(
    activity: dict[str, Any],
) -> None:
    assert "sinceTheRide" not in ride_prompt_view(_packet(activity=activity))


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "- **Now**: soup and bread — no refuel window has been missed, the oven is still warm.",
            "- **Now**: soup and bread.",
        ),
        (
            "Eat soon. You're still inside the refuelling window. Then rest.",
            "Eat soon. Then rest.",
        ),
        ("Drink 500 ml, and the refuel window is still open.", "Drink 500 ml."),
        ("The refuel window hasn't closed, so eat a proper meal now.", "Eat a proper meal now."),
    ],
)
def test_a_refuel_window_that_has_passed_is_not_said_to_be_open(said: str, now: str) -> None:
    text, record = check_read_facts(said, _packet())
    assert text == now
    assert [item["check"] for item in record] == ["refuelWindow"]


def test_a_refuel_window_that_is_open_or_said_to_be_closed_is_left() -> None:
    open_still = "Drink 500 ml, and the refuel window is still open."
    assert _checked(open_still, generatedAtUtc="2032-06-15T11:20:00Z") == open_still
    closed = "The usual refuel window has closed, so eat your next meal as normal."
    assert _checked(closed) == closed
    on_condition = "If the refuel window is still open when you read this, eat first."
    assert _checked(on_condition) == on_condition


# -- 4: the nights before the next hard ride -------------------------------------------


@pytest.mark.parametrize(
    ("day", "nights"),
    [
        (date(2032, 6, 16), "1: tonight"),
        (date(2032, 6, 17), "2: tonight and Wednesday night"),
        (date(2032, 6, 18), "3: tonight, Wednesday night and Thursday night"),
    ],
)
def test_the_nights_before_the_next_hard_ride_are_counted(day: date, nights: str) -> None:
    ride = next_hard_ride(_hard(day), subject_date=DAY, swap=None, written=DAY)
    assert ride["nightsBefore"] == nights


def test_a_read_written_another_day_counts_no_nights() -> None:
    late = next_hard_ride(_hard(), subject_date=DAY, swap=None, written=date(2032, 6, 16))
    assert "nightsBefore" not in late


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "You finished it strongly, and tonight is the only recovery night until your next "
            "hard ride.",
            "You finished it strongly.",
        ),
        (
            "Thursday is hard, and tonight is your one night to recover, so get to bed early.",
            "Thursday is hard, so get to bed early.",
        ),
        ("Eat well. You have only one night before it. Rest up.", "Eat well. Rest up."),
        (
            "After a ride like this, eat well — tonight is your one recovery night before then.",
            "After a ride like this, eat well.",
        ),
        ("Eat well (tonight is your only recovery chance before then).", "Eat well."),
    ],
)
def test_tonight_is_not_the_only_night_when_there_are_two(said: str, now: str) -> None:
    text, record = check_read_facts(said, _packet())
    assert text == now
    assert [item["check"] for item in record] == ["onlyNight"]


def test_the_only_night_is_left_when_it_is_or_is_about_tomorrow() -> None:
    said = "You finished well, and tonight is your only night before it."
    one = {"session": "Sweet Spot", "nightsBefore": "1: tonight"}
    assert _checked(said, nextHardRide=one) == said
    assert _checked(said, nextHardRide=None) == said
    for true in (
        "You finished well, and tonight is your only night before tomorrow's ride.",
        "Wednesday is easy, and tonight is your only night before it.",
        "Tonight is your last night of the holiday.",
        "Only one night of poor sleep will not undo this before Thursday.",
        "This is your one chance to ride outside before the rain.",
    ):
        assert check_read_facts(true, _packet()) == (true, [])


# -- 5: the range of the efforts' peaks ------------------------------------------------------------


def test_the_efforts_are_given_by_the_target_they_were_set() -> None:
    assert ride_prompt_view(_packet())["execution"]["effortsByTarget"] == [
        {
            "target": "80% of FTP",
            "length": "40 s",
            "efforts": 1,
            "peak": "162 W (81% of FTP)",
            "heldAverage": "158 W (79% of FTP)",
        },
        {
            "target": "90% of FTP",
            "length": "40 s",
            "efforts": 3,
            "peak": "184 to 193 W (92% to 96.5% of FTP)",
            "heldAverage": "175 to 179 W (87.5% to 89.5% of FTP)",
        },
    ]


def test_an_effort_not_ridden_or_with_no_power_is_not_in_the_ranges() -> None:
    not_ridden = {**_effort(0, 0), "recordedSec": 0}
    [group] = ride_prompt_view(_packet(intervals=[*EFFORTS[1:], not_ridden]))["execution"][
        "effortsByTarget"
    ]
    assert group["efforts"] == 3
    assert group["peak"].startswith("184 to 193 W")
    bare = {key: value for key, value in _effort(1, 1).items() if "ower" not in key}
    view = ride_prompt_view(_packet(intervals=[bare]))
    assert "effortsByTarget" not in view["execution"]


def test_the_low_end_of_the_peaks_is_the_lowest_peak() -> None:
    said = "Your efforts peaked at 92–97% of FTP (175–193 W) against a 90% target."
    text, record = check_read_facts(said, _packet())
    assert text == "Your efforts peaked at 92–97% of FTP (184–193 W) against a 90% target."
    assert [item["check"] for item in record] == ["peakRange"]


@pytest.mark.parametrize(
    "said",
    [
        "Peaks of 184–193 W.",
        "The last two peaked at 188–193 W.",
        "Peaks ran 162–193 W, primer included.",
        "You held 175–179 W and never faded.",
        "Your heart rate peaked at 175–193 bpm.",
        "You held 175–193 W across the block.",
        "Your peaks were tidy and you held 175–193 W across the block.",
    ],
)
def test_a_range_that_is_right_or_is_not_of_peaks_is_left(said: str) -> None:
    assert check_read_facts(said, _packet()) == (said, [])


# -- 6: a rise that is still below his usual rate --------------------------------------------------


def _rollup(trend: str, four: float, twelve: float) -> StrengthBriefResult:
    def window(rate: float, weeks: int) -> WindowStats:
        return WindowStats(
            session_count=round(rate * weeks),
            total_duration_min=0,
            total_load_proxy=0.0,
            sessions_per_week=rate,
        )

    return StrengthBriefResult(
        as_of_date=DAY,
        window_4w=window(four, 4),
        window_12w=window(twelve, 12),
        recent_sessions=[],
        trend=trend,
        trend_reason="Recent 2-week rate (3.0/wk) set beside prior 2-week rate (1.0/wk).",
    )


@pytest.mark.parametrize(
    ("trend", "four", "twelve", "said", "ends"),
    [
        ("increasing", 2.0, 4.0, "mixed", "is still below the 12-week rate (4.0/wk), so"),
        ("decreasing", 4.0, 2.0, "mixed", "is still above the 12-week rate (2.0/wk), so"),
        ("increasing", 4.0, 3.0, "increasing", "is above the 12-week rate (3.0/wk)."),
        ("increasing", 3.0, 3.1, "increasing", "is level with the 12-week rate (3.1/wk)."),
        ("stable", 2.0, 4.0, "stable", "is below the 12-week rate (4.0/wk)."),
    ],
)
def test_a_fortnight_s_rise_is_held_against_the_twelve_weeks(
    trend: str, four: float, twelve: float, said: str, ends: str
) -> None:
    packet = _consistency_packet(_rollup(trend, four, twelve))
    assert packet["trend"] == said
    assert packet["trendReason"].startswith("Recent 2-week rate (3.0/wk)")
    assert f"Circuits included, the 4-week rate ({four:.1f}/wk) {ends}" in packet["trendReason"]


def test_his_dumbbell_rate_has_its_own_twelve_weeks() -> None:
    """Beside the all-sessions rate alone, trial reads held his dumbbells against that."""

    rollup = _rollup("increasing", 2.0, 4.0)
    twelve = replace(rollup.window_12w, loaded_sessions=18)
    packet = _consistency_packet(replace(rollup, window_12w=twelve))
    assert packet["loadedSessionsPerWeek12w"] == 1.5


def test_too_few_sessions_to_say_stays_that_way() -> None:
    packet = _consistency_packet(_rollup("insufficient_data", 0.25, 0.1))
    assert packet["trend"] == "insufficient_data"
    assert "12-week" not in packet["trendReason"]


# -- 7: a worry about the plan reaches Craig ------------------------------------------------------


@pytest.mark.parametrize(
    "note",
    [
        "Good legs. I'm worried this plan is far too easy for me now.",
        "I am concerned that two recovery weeks in a row will lose my fitness.",
        "The sessions are not hard enough lately.",
        "I disagree with the coach on moving Tuesday.",
    ],
)
def test_a_worry_about_the_plan_is_known(note: str) -> None:
    assert worries_about_plan(note)


@pytest.mark.parametrize(
    "note",
    [
        None,
        "",
        "Steady ride, legs fine.",
        "No concerns about the session at all.",
        "Not worried about the plan.",
        "The wind was too hard to ride into.",
        "The trainer dropped out, which was frustrating.",
    ],
)
def test_an_ordinary_note_is_not_one(note: str | None) -> None:
    assert not worries_about_plan(note)


WORRY = "Fine today, but I'm worried the plan is too easy now."


async def _items(db_conn: AsyncConnection) -> list[ImprovementItem]:
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        rows = await session.scalars(
            select(ImprovementItem).where(ImprovementItem.kind == "plan_worry")
        )
        return list(rows)


async def _save(service: DailyLoopService, profile: Any, ride: Any, row: Any, note: str) -> None:
    await service.upsert_post_ride_checkin(
        profile,
        subject_date=DAY,
        activity_id=ride.id,
        subjective_score=None,
        rpe=4,
        feel=None,
        notes=note,
    )
    await service.upsert_adherence(
        profile,
        subject_date=DAY,
        planned_workout_id=row.id,
        adherence_status="completed",
        rpe=4,
        feel=None,
        notes=note,
        actual_workout_json={},
    )


async def test_a_worry_in_a_session_note_is_filed_once(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )
    profile = await _seed(session)
    row, ride = _row(user_id=profile.id), _ride(user_id=profile.id)
    session.add_all([row, ride])
    await session.flush()
    monkeypatch.setattr(improvement_items, "RECORDING_ENABLED", True)
    monkeypatch.setattr(
        improvement_items,
        "_session_factory",
        async_sessionmaker(
            bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ),
    )
    service = DailyLoopService(session)

    await _save(service, profile, ride, row, "Steady, legs fine.")
    assert await _items(db_conn) == []

    # The app saves a session's note twice, beside the ride and beside the planned session.
    await _save(service, profile, ride, row, WORRY)
    [item] = await _items(db_conn)
    assert (item.source, item.state, item.lane) == ("correction", "new", None)
    assert item.words == {"mark": WORRY}
    assert item.occurrences == 2
    assert item.user_id == profile.id
    # His words are only in ``words``, which the retention job wipes.
    beside = json.dumps([item.summary, item.detail, item.source_refs, item.fingerprint])
    assert "easy" not in beside and "worried" not in beside
    assert improvement_items.figures_in(item.summary) == []


# -- the finished read ---------------------------------------------------------------------------


def test_a_true_read_is_left_as_it_was_written() -> None:
    read = (
        "# Tuesday 15 Jun\n\n"
        "## How it went\n"
        "You rode it as planned. Your efforts peaked at 184–193 W.\n\n"
        "## Recovery\n"
        "- **Tonight**: an early night; you have two before Thursday.\n"
        "- **Tomorrow**: easy.\n"
    )
    assert check_read_facts(read, _packet()) == (read, [])


def test_the_only_line_of_a_section_is_never_taken_out() -> None:
    read = "## Recovery\nThe refuel window is still open.\n\n## Tomorrow\nEasy."
    text, record = check_read_facts(read, _packet())
    assert text == read
    assert [(item["check"], item["now"]) for item in record] == [("refuelWindow", None)]


def test_a_bullet_that_was_only_the_claim_goes_with_it() -> None:
    read = "- Eat a meal.\n- **Now**: the refuel window is still open.\n- Rest."
    assert _checked(read) == "- Eat a meal.\n- Rest."


@pytest.mark.parametrize("packet", [{}, {"thisMorning": None, "intervals": None}])
def test_a_packet_without_the_facts_changes_nothing(packet: dict[str, Any]) -> None:
    said = "HRV at 52 ms, and tonight is your only night before it. Peaks of 175–193 W."
    assert check_read_facts(said, packet) == (said, [])


class _Client:
    def __init__(self, said: str) -> None:
        self.said = said

    async def generate(self, **_: Any) -> ClaudeGenerationResult:
        return ClaudeGenerationResult(self.said, {"id": "stub"}, "claude-test")


async def _written(session: AsyncSession, said: str) -> Any:
    profile = await _seed(session)
    ride = _ride(user_id=profile.id)
    ride.end_utc = datetime(2020, 1, 1)
    session.add_all([_row(user_id=profile.id), ride, _stored_morning(profile)])
    await session.flush()
    result = await PostWorkoutAnalysisService(session).generate_and_store(
        profile, ride, client=_Client(said), commit=False
    )
    return result.analysis


async def test_the_stored_read_is_the_checked_one(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    stored = await _written(session, "Eat well. The refuel window is still open. Rest.")
    assert stored.output_markdown == "Eat well. Rest."
    [change] = stored.raw_response["factCheck"]
    assert change["check"] == "refuelWindow"


async def test_a_check_that_fails_never_costs_him_the_read(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> Any:
        raise RuntimeError("no")

    monkeypatch.setattr(read_fact_check, "_check", broken)
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    stored = await _written(session, "Eat well. Rest.")
    assert stored.output_markdown == "Eat well. Rest."
    assert "factCheck" not in stored.raw_response


def test_no_prompt_was_changed() -> None:
    assert RIDE_VERSION == "post-workout-analysis-v25-2026-12-29"
    assert STRENGTH_VERSION == "post-strength-analysis-v15-2026-12-29"

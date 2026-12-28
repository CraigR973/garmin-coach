"""Batch 310 — after a holiday, an HRV average still catching up is a little off.

Since Batch 304 a 7-day HRV dip that lasts marks autonomic clearly off. After a holiday
the 7-day mean lags his nights: a week away sits well under his usual, and even with his
nights back to normal from his first night home the week stays marked for three more
mornings, so his first hard session back (a Sweet Spot, in a consolidation week) would be
eased a zone. Craig's rule: a marked 7-day reading counts as a little off when the seven
nights it averages include a night he slept away, last night was at home, and his last two
nights are each at or above the line the reading itself uses (his normal minus the
smallest worthwhile change). It never takes a little off to nothing, and every floor still
runs.

The nights are the invented season's (``tests/replay_season.py``, Batch 338):

* **The return from the second holiday**, back to normal at once and gradually.
* **The edges**: a night away is dated by the morning after it; one night under the line;
  nights still low; still away; a mild reading; the floors.
* **The return from the first holiday, through the replay**: the only mornings it changes.
* **From now on only**: a graded morning stored before the rule replays without it, and
  one stored with it replays from the nights away it saw, whatever the record says later.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

import pytest

from src.models.coaching import DailyMetric, PlanBlock, Sleep
from src.services.holiday_pause import HolidayWindow
from src.services.morning_verdict import _hrv_rail, graded_verdict_packet
from src.services.verdict_grading import (
    ACTION_AS_PLANNED,
    ACTION_EASE_HARD,
    ACTION_HOLD_TARGETS,
    ACTION_MOVE_OR_HOLD,
    ACTION_NO_TRAINING,
    ACTION_OFF_THE_BIKE,
    ACTION_RECOVERY,
    ACTION_SHORTENED_Z2,
    DOMAIN_AUTONOMIC,
    THRESHOLDS,
    GradedVerdict,
    GradingInputs,
    SignalReading,
    build_grading_inputs,
    classify_session,
    grade,
    mark_facing_phrase,
    week_nights_away,
)
from src.tools.verdict_replay import (
    MorningRead,
    ReplayReport,
    _planned_workouts_from_packet,
    render_rule_comparison,
    replay_morning,
)
from tests.replay_season import (
    DIP_MON,
    DIP_SUN,
    HOME_FRI,
    HOME_MON,
    HOME_SAT,
    HOME_SUN,
    HOME_THU,
    HOME_TUE,
    HOME_WED,
    ILLNESS_NIGHT,
    LAST_NIGHT,
    RETURN_POOR_NIGHT,
    RETURN_VO2,
)
from tests.test_batch_295_verdict_grading import (
    BASE_FEEL,
    BASE_HRV,
    BASE_SLEEP,
    DAY,
    _acute,
    _holiday_windows,
    _inputs,
    _load_fixture,
    _metrics,
    _replayed,
)

CATCHING_UP = "hrv_7_day_catching_up"

#: His first hard session back, in the consolidation week.
SWEET_SPOT = classify_session(
    session_id="sweet-spot",
    title="Sweet Spot 1 x 20 min",
    workout_type="bike_sweet_spot",
    planned_minutes=50,
    ir={"steps": [{"durationSec": 1200, "powerStartPct": 90, "powerEndPct": 90}]},
)

#: Two returns, nightly from the Sunday: his last two nights away still low, then back to
#: 64 ms from his first night home; or a gradual return.
BACK_AT_ONCE = (54, 54, *[64] * 14)
GRADUAL = (54, 54, 57, 59, 62, *[64] * 11)


@pytest.fixture(scope="module")
def fixture() -> dict[str, Any]:
    return _load_fixture()


def _recorded_nights(fixture: dict[str, Any]) -> dict[date, float]:
    """The season's overnight HRV as the engine reads it: the wake rows, to LAST_NIGHT."""
    return {
        date.fromisoformat(row[0]): float(row[2])
        for row in fixture["wakeMetrics"]
        if row[2] is not None
    }


def _blocks(fixture: dict[str, Any]) -> list[PlanBlock]:
    return [
        PlanBlock(
            name=name,
            block_type=block_type,
            start_date=date.fromisoformat(start),
            end_date=date.fromisoformat(end),
        )
        for name, block_type, start, end in fixture["blocks"]
    ]


def _return_morning(
    fixture: dict[str, Any],
    day: date,
    future: Sequence[float],
    *,
    windows: Sequence[HolidayWindow] | None = None,
    symptoms: str | None = None,
    rhr_rise: int = 0,
) -> GradingInputs:
    """One morning of his return, through the live builder, with nothing else off.

    The season's recorded nights, then ``future`` after them; the acute rail computed from
    them as the morning computes it; the season's holiday windows and plan blocks.
    """
    nights = {
        **_recorded_nights(fixture),
        **{LAST_NIGHT + timedelta(days=i): float(v) for i, v in enumerate(future, start=1)},
    }
    history = {night: value for night, value in nights.items() if night < day}
    rail = _hrv_rail(
        DailyMetric(calendar_date=day, hrv_last_night_avg_ms=nights.get(day)),
        [
            DailyMetric(calendar_date=night, hrv_last_night_avg_ms=value)
            for night, value in sorted(history.items())
        ],
    )
    acute = {**_acute(symptoms=symptoms, rhr_rise=rhr_rise), "overnightHrv": rail}
    acute["requiresBikeRest"] = acute["requiresBikeRest"] or rail["requiresBikeRest"]
    inputs = build_grading_inputs(
        subject_date=day,
        acute=acute,
        last_night_hrv_ms=nights.get(day),
        hrv_history=history,
        sleep_score_raw=80,
        sleep_score_age_adjusted=80,
        sleep_minutes=450.0,
        sleep_minutes_history={
            day - timedelta(days=offset): BASE_SLEEP[offset % 3] for offset in range(1, 85)
        },
        acwr=1.0,
        recovery_time_min=600.0,
        yesterday_load="easy",
        feel=8,
        feel_history={
            day - timedelta(days=offset): BASE_FEEL[offset % 3] for offset in range(1, 31)
        },
        readiness_level="HIGH",
        readiness_score=70.0,
        readiness_lower_quartile=55.0,
        planned_workouts=(),
        rest_day=False,
        blocks=_blocks(fixture),
        holiday_windows=_holiday_windows(fixture) if windows is None else windows,
    )
    return replace(inputs, sessions=(SWEET_SPOT,))


def _week(verdict: GradedVerdict) -> SignalReading:
    """The 7-day HRV reading, whichever line rated it."""
    return next(
        signal
        for signal in verdict.domain(DOMAIN_AUTONOMIC).signals
        if signal.signal.startswith("hrv_7_day")
    )


def _actions(verdict: GradedVerdict) -> list[str]:
    return [item.action for item in verdict.actions]


def _without_rule(inputs: GradingInputs) -> GradedVerdict:
    return grade(replace(inputs, hrv_holiday_catch_up=False))


def _words(week: int, usual: int) -> str:
    return (
        "your HRV is back to normal, but your 7-day average is still catching up after "
        f"your holiday ({week} ms against {usual})"
    )


# -- a night away is dated by the morning after it ---------------------------------------


@pytest.mark.parametrize(
    ("day", "away"),
    [
        # He flew out on the morning of Sunday 30 May: that morning's night was at home, so
        # the training dip before it is not a holiday week.
        (DIP_SUN, []),
        (date(2032, 5, 31), ["2032-05-31"]),
        (
            date(2032, 6, 6),
            ["2032-05-31", "2032-06-01", "2032-06-02", "2032-06-03", "2032-06-04"]
            + ["2032-06-05", "2032-06-06"],
        ),
        # Home on the evening of 7 June: the night before the 8th is his first at home.
        (
            HOME_TUE,
            ["2032-06-02", "2032-06-03", "2032-06-04", "2032-06-05", "2032-06-06"] + ["2032-06-07"],
        ),
        (HOME_SUN, ["2032-06-07"]),
        (HOME_MON, []),
        # The first holiday: away 1-5 March, his nights dated 2-5 March.
        (date(2032, 3, 6), ["2032-03-02", "2032-03-03", "2032-03-04", "2032-03-05"]),
        (RETURN_VO2, ["2032-03-05"]),
        (date(2032, 3, 12), []),
    ],
)
def test_a_night_away_is_dated_by_the_morning_after_it(
    fixture: dict[str, Any], day: date, away: list[str]
) -> None:
    nights = week_nights_away(day, _holiday_windows(fixture))
    assert sorted(night.isoformat() for night in nights) == away


# -- the return from the second holiday --------------------------------------------------


@pytest.mark.parametrize(
    ("day", "signal", "rating", "without"),
    [
        # His last night away was still low, so two nights are not back yet.
        (HOME_TUE, "hrv_7_day", "marked", "marked"),
        (HOME_WED, CATCHING_UP, "mild", "marked"),
        (HOME_THU, CATCHING_UP, "mild", "marked"),
        (HOME_FRI, CATCHING_UP, "mild", "marked"),
        # The week has caught up by itself.
        (HOME_SAT, "hrv_7_day", "none", "none"),
    ],
)
def test_back_to_normal_from_his_first_night_home(
    fixture: dict[str, Any], day: date, signal: str, rating: str, without: str
) -> None:
    inputs = _return_morning(fixture, day, BACK_AT_ONCE)
    reading = _week(grade(inputs))
    assert (reading.signal, reading.rating) == (signal, rating)
    assert _week(_without_rule(inputs)).rating == without


def test_his_first_hard_session_back_is_held_not_eased(fixture: dict[str, Any]) -> None:
    """In the consolidation week, with nothing else off: the Sweet Spot holds."""
    inputs = _return_morning(fixture, HOME_WED, BACK_AT_ONCE)
    verdict = grade(inputs)
    assert verdict.label == "Green (held)"
    assert _actions(verdict) == [ACTION_HOLD_TARGETS]
    assert verdict.summary == f"One thing is a little off: {_words(56, 63)}."

    before = _without_rule(inputs)
    assert before.label == "Amber"
    assert _actions(before) == [ACTION_EASE_HARD]


def test_the_words_carry_his_numbers_each_morning(fixture: dict[str, Any]) -> None:
    summaries = {
        day: grade(_return_morning(fixture, day, BACK_AT_ONCE)).summary
        for day in (HOME_WED, HOME_THU, HOME_FRI)
    }
    assert summaries == {
        HOME_WED: f"One thing is a little off: {_words(56, 63)}.",
        HOME_THU: f"One thing is a little off: {_words(58, 63)}.",
        HOME_FRI: f"One thing is a little off: {_words(60, 63)}.",
    }


@pytest.mark.parametrize(
    ("day", "rating"),
    [
        (HOME_TUE, "marked"),
        (HOME_WED, "marked"),
        (HOME_THU, "marked"),
        # 62 then 64 ms: two nights back.
        (HOME_FRI, "mild"),
        (HOME_SAT, "mild"),
        (HOME_SUN, "none"),
    ],
)
def test_a_gradual_return(fixture: dict[str, Any], day: date, rating: str) -> None:
    reading = _week(grade(_return_morning(fixture, day, GRADUAL)))
    assert reading.rating == rating
    if rating == "mild":
        assert reading.signal == CATCHING_UP


# -- the edges ---------------------------------------------------------------------------


def test_one_night_under_the_line_at_home_marks_the_week_again(fixture: dict[str, Any]) -> None:
    """A 55 ms night on the Thursday ends it: that morning and the next are marked again.

    304's streak counts the 7-day rating, which this rule leaves alone, so on the Friday the
    lifted Wednesday still counts among the mornings under the line (19, from the dip's
    Monday).
    """
    dipped = (54, 54, 64, 64, 55, *[64] * 11)
    readings = {
        day: _week(grade(_return_morning(fixture, day, dipped)))
        for day in (HOME_WED, HOME_THU, HOME_FRI)
    }
    assert (readings[HOME_WED].signal, readings[HOME_WED].rating) == (CATCHING_UP, "mild")
    assert (readings[HOME_THU].signal, readings[HOME_THU].rating) == ("hrv_7_day", "marked")
    friday = readings[HOME_FRI]
    assert (friday.signal, friday.rating) == ("hrv_7_day_persistent", "marked")
    assert friday.streak == (HOME_FRI - DIP_MON).days + 1 == 19


def test_nights_still_low_once_home_stay_marked(fixture: dict[str, Any]) -> None:
    still_low = (54,) * 16
    for offset in range(7):
        day = HOME_TUE + timedelta(days=offset)
        reading = _week(grade(_return_morning(fixture, day, still_low)))
        assert reading.rating == "marked", day
        assert reading.signal != CATCHING_UP, day


def test_it_waits_until_he_is_home(fixture: dict[str, Any]) -> None:
    """Back to normal while still away: his last morning there stays marked, the first at
    home is lifted."""
    back_while_away = (64,) * 16
    last_away = HOME_TUE - timedelta(days=1)
    away = _week(grade(_return_morning(fixture, last_away, back_while_away)))
    assert away.rating == "marked"
    home = _week(grade(_return_morning(fixture, HOME_TUE, back_while_away)))
    assert (home.signal, home.rating) == (CATCHING_UP, "mild")


def test_without_a_holiday_the_lag_still_counts(fixture: dict[str, Any]) -> None:
    """The same nights with no holiday recorded: the Wednesday stays clearly off under
    310's own reach. 311 answered the question: any dip now catches up (``test_batch_311``)."""
    inputs = _return_morning(fixture, HOME_WED, BACK_AT_ONCE, windows=[])
    assert inputs.hrv_nights_away == frozenset()
    assert _week(grade(replace(inputs, hrv_catch_up_any_dip=False))).rating == "marked"


def test_a_mild_reading_stays_mild_and_takes_the_words() -> None:
    """A week a little under his line, two nights away in it, the last two back: still mild.

    The rule never takes "a little off" to nothing, so a hard session is still held.
    """
    week = [40.0, 40.0, 46.0, 46.0, 46.0, 46.0, 46.0]  # mean 44.3, under 44.96, over 42.92
    nights = [(DAY - timedelta(days=offset), BASE_HRV[offset % 3]) for offset in range(90, 6, -1)]
    nights[-2:] = [(DAY - timedelta(days=8), 55.0), (DAY - timedelta(days=7), 52.0)]
    nights += [(DAY - timedelta(days=6 - i), value) for i, value in enumerate(week)]
    inputs = replace(
        _inputs(),
        hrv_nights=tuple(nights),
        hrv_nights_away=frozenset({DAY - timedelta(days=6), DAY - timedelta(days=5)}),
    )
    before = _week(_without_rule(inputs))
    assert (before.signal, before.rating) == ("hrv_7_day", "mild")

    verdict = grade(inputs)
    reading = _week(verdict)
    assert (reading.signal, reading.rating) == (CATCHING_UP, "mild")
    assert verdict.label == "Green (held)"


def test_304s_low_night_clause_is_never_lifted() -> None:
    """A low week with last night under his acute floor stays marked, whatever else holds."""
    week = [43.0, 43.0, 43.0, 43.0, 43.0, 46.0, 46.0]  # mild, and only since today
    nights = [(DAY - timedelta(days=offset), BASE_HRV[offset % 3]) for offset in range(90, 6, -1)]
    nights[-2:] = [(DAY - timedelta(days=8), 55.0), (DAY - timedelta(days=7), 55.0)]
    nights += [(DAY - timedelta(days=6 - i), value) for i, value in enumerate(week)]
    inputs = replace(
        _inputs(overnight="capped"),
        hrv_nights=tuple(nights),
        hrv_nights_away=frozenset({DAY - timedelta(days=6)}),
    )
    reading = _week(grade(inputs))
    assert (reading.signal, reading.rating) == ("hrv_7_day_low_night", "marked")


@pytest.mark.parametrize(
    ("symptoms", "rhr_rise", "status", "floor", "action"),
    [
        ("fever_aches", 0, "Red", "no_training", ACTION_NO_TRAINING),
        (None, 7, "Amber", "bike_rest", ACTION_OFF_THE_BIKE),
    ],
)
def test_the_floors_still_run(
    fixture: dict[str, Any],
    symptoms: str | None,
    rhr_rise: int,
    status: str,
    floor: str,
    action: str,
) -> None:
    inputs = _return_morning(fixture, HOME_WED, BACK_AT_ONCE, symptoms=symptoms, rhr_rise=rhr_rise)
    for verdict in (grade(inputs), _without_rule(inputs)):
        assert (verdict.status, verdict.floor, _actions(verdict)) == (status, floor, [action])


# -- the return from the first holiday, through the replay ---------------------------------

#: (without the rule, with it), each as the label and the actions.
RETURN: dict[date, tuple[tuple[str, list[str]], tuple[str, list[str]]]] = {
    # A very poor night is still clearly off; his HRV is back to normal: Amber, Zone 2 kept.
    RETURN_POOR_NIGHT: (("Red", [ACTION_SHORTENED_Z2]), ("Amber", [ACTION_AS_PLANNED])),
    # Nothing else off: the VO2 is moved or held at its targets, not eased.
    RETURN_VO2: (("Amber", [ACTION_EASE_HARD]), ("Green (held)", [ACTION_MOVE_OR_HOLD])),
}
#: The nights away inside each morning's week (away 1-5 March: nights 2-5 March).
RETURN_NIGHTS_AWAY = {
    RETURN_POOR_NIGHT: ["2032-03-04", "2032-03-05"],
    RETURN_VO2: ["2032-03-05"],
}


@pytest.fixture(scope="module")
def replayed(fixture: dict[str, Any]) -> dict[date, Any]:
    """The fixture as 310 left it; 311's wider reach is pinned in ``test_batch_311``."""
    return _replayed(fixture, before=311)


@pytest.fixture(scope="module")
def before(fixture: dict[str, Any]) -> dict[date, Any]:
    return _replayed(fixture, before=310)


def _shown(morning: Any) -> tuple[str, list[str]]:
    return morning.graded_label, _actions(morning.graded)


@pytest.mark.parametrize("day", sorted(RETURN))
def test_both_mornings_are_held_at_a_little_off(
    replayed: dict[date, Any], before: dict[date, Any], day: date
) -> None:
    old, new = RETURN[day]
    assert _shown(before[day]) == old
    assert _shown(replayed[day]) == new
    reading = _week(replayed[day].graded)
    assert (reading.signal, reading.rating) == (CATCHING_UP, "mild")
    assert replayed[day].graded.references["hrvWeekNightsAway"] == RETURN_NIGHTS_AWAY[day]


def test_every_other_morning_is_unchanged(
    replayed: dict[date, Any], before: dict[date, Any]
) -> None:
    others = sorted(set(replayed) - set(RETURN))
    assert len(others) == 12
    for day in others:
        assert _shown(replayed[day]) == _shown(before[day]), day


def test_it_reads_in_the_signed_off_words(replayed: dict[date, Any]) -> None:
    assert replayed[RETURN_VO2].graded.summary == (f"One thing is a little off: {_words(59, 63)}.")


def test_a_training_dip_before_a_holiday_stays_clearly_off(replayed: dict[date, Any]) -> None:
    """A night at home (he flew out that morning): the dip before it still counts."""
    morning = replayed[DIP_SUN]
    assert _shown(morning) == ("Red", [ACTION_RECOVERY])
    assert _week(morning.graded).rating == "marked"
    assert morning.graded.references["hrvWeekNightsAway"] == []


# -- the committed replay shows what the rule changes ------------------------------------


def _report(mornings: dict[date, Any]) -> ReplayReport:
    days = sorted(mornings)
    return ReplayReport(start=days[0], end=days[-1], mornings=[mornings[day] for day in days])


def test_the_replay_can_grade_without_the_rule(
    fixture: dict[str, Any], before: dict[date, Any]
) -> None:
    without = _replayed(fixture, rules_off={"hrv_holiday_catch_up", "hrv_catch_up_any_dip"})
    assert {day: _shown(morning) for day, morning in without.items()} == {
        day: _shown(morning) for day, morning in before.items()
    }


def test_the_replay_refuses_a_rule_it_does_not_know(fixture: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="unknown graded rules"):
        _replayed(fixture, rules_off={"hrv_holiday"})


def test_the_comparison_lists_exactly_those_two(
    fixture: dict[str, Any], replayed: dict[date, Any]
) -> None:
    # 311's wider reach off too, as the ``replayed`` fixture has it.
    without = _replayed(fixture, rules_off={"hrv_holiday_catch_up", "hrv_catch_up_any_dip"})
    text = render_rule_comparison(
        _report(replayed), _report(without), rules_off={"hrv_holiday_catch_up"}
    )
    assert "Batch 310, the HRV average catching up after a holiday" in text
    assert "- **Changed:** 2 of 14 mornings" in text
    assert "| Wed 10 Mar | Red | Amber | shortened_zone2 → as_planned |" in text
    assert "| Thu 11 Mar | Amber | Green (held) | ease_hard → move_or_hold |" in text
    reds = sum(m.graded.status == "Red" for m in without.values())
    assert f"- **Red, without → with:** {reds} → {reds - 1}" in text


# -- from now on only --------------------------------------------------------------------


def _replay_as_stored(
    fixture: dict[str, Any],
    morning: Any,
    day: date,
    references: dict[str, Any],
    *,
    windows: Sequence[HolidayWindow],
) -> Any:
    """Replay ``morning`` as production would have stored it, with ``references``."""
    [day_packet] = [m for m in fixture["mornings"] if m["subjectDate"] == day.isoformat()]
    planned = _planned_workouts_from_packet(day, day_packet["plannedWorkouts"])
    packet = graded_verdict_packet(morning.context, morning.graded, planned, breathwork_line=None)
    read = MorningRead(
        id=uuid.uuid4(),
        subject_date=day,
        generated_at_utc=datetime.combine(day, datetime.min.time()),
        created_at=datetime.combine(day, datetime.min.time()),
        verdict=packet["status"],
        daily_metrics=day_packet["dailyMetrics"],
        sleep=day_packet["sleep"],
        manual_entries=day_packet["manualEntries"],
        planned_workouts=day_packet["plannedWorkouts"],
        yesterday_load=day_packet["yesterdayLoad"],
        rest_day=day_packet["restDay"],
        readiness_trend=None,
        age_adjusted=day_packet["ageAdjusted"],
        engine=packet["engine"],
        acute=packet["acutePhysiology"],
        held=packet["held"],
        references=references,
    )
    sleeps = {
        date.fromisoformat(row[0]): Sleep(
            calendar_date=date.fromisoformat(row[0]),
            duration_sec=row[1],
            resting_heart_rate_bpm=row[2],
            average_spo2_pct=row[3],
            lowest_spo2_pct=row[4],
            average_respiration=row[5],
        )
        for row in fixture["sleeps"]
    }
    return replay_morning(
        read,
        metrics=_metrics(fixture["wakeMetrics"]),
        baseline_metrics=_metrics(fixture["preferredMetrics"]),
        sleeps=sleeps,
        feels={date.fromisoformat(d): score for d, score in fixture["feels"]},
        blocks=_blocks(fixture),
        holiday_windows=windows,
    )


def test_a_morning_graded_before_the_rule_replays_without_it(
    fixture: dict[str, Any], before: dict[date, Any]
) -> None:
    """A morning as it would have been stored before 310: neither key."""
    day = RETURN_VO2
    references = dict(before[day].graded.references)
    references.pop("hrvHolidayCatchUp")
    references.pop("hrvWeekNightsAway")

    again = _replay_as_stored(
        fixture, before[day], day, references, windows=_holiday_windows(fixture)
    )

    assert again.shown_label == "Amber"
    assert again.graded_label == "Amber"
    assert again.reproduces_production is True


def test_a_morning_graded_with_the_rule_off_replays_with_it_off(
    fixture: dict[str, Any], before: dict[date, Any]
) -> None:
    """The flag decides, not the nights: stored off, with its nights away, it stays off."""
    day = RETURN_VO2
    references = dict(before[day].graded.references)
    assert references["hrvHolidayCatchUp"] is False
    assert references["hrvWeekNightsAway"] == [ILLNESS_NIGHT.isoformat()]

    again = _replay_as_stored(
        fixture, before[day], day, references, windows=_holiday_windows(fixture)
    )

    assert again.graded_label == "Amber"
    assert again.reproduces_production is True


def test_a_morning_graded_under_the_rule_replays_from_what_it_saw(
    fixture: dict[str, Any], replayed: dict[date, Any]
) -> None:
    """Stored under the rule, it replays the same even if the holiday record changes."""
    day = RETURN_VO2
    references = dict(replayed[day].graded.references)
    assert references["hrvHolidayCatchUp"] is True
    assert references["hrvWeekNightsAway"] == [ILLNESS_NIGHT.isoformat()]

    for windows in (_holiday_windows(fixture), []):
        again = _replay_as_stored(fixture, replayed[day], day, references, windows=windows)
        assert again.shown_label == "Green (held)"
        assert again.graded_label == "Green (held)"
        assert again.reproduces_production is True


# -- the table states the line and its source honestly -----------------------------------


def test_the_table_states_the_catch_up_line_and_its_source() -> None:
    line = THRESHOLDS["hrv_catch_up_nights"]
    assert line.value == 2
    assert line.source.startswith("an engineering choice")
    assert "one night swings several ms" in line.source
    assert "only in the 7 days after a holiday" in line.source
    assert "a little off" in line.reason


def test_the_7_day_marked_line_no_longer_claims_it_never_fired() -> None:
    line = THRESHOLDS["hrv_week_marked_sd"]
    assert "never fired" not in line.reason
    assert "first fired on a holiday's low week" in line.reason


def test_the_phrase_is_the_one_craig_signed_off() -> None:
    reading = SignalReading(
        domain=DOMAIN_AUTONOMIC,
        signal=CATCHING_UP,
        rating="mild",
        value=41.29,
        reference=None,
        reason="",
        usual=46.54,
    )
    assert mark_facing_phrase(reading) == _words(41, 47)

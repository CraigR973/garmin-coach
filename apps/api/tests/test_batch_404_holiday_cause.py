"""Batch 404: after a holiday, the app names it as the likely cause, and the reads know.

Dates and figures here are invented. The holiday is entered as 2-9 Mar (away the nights of
2-8 Mar, waking away 3-9 Mar), so its settle date is 16 Mar; the journey home is a check-in's
travel on 10 Mar, settling on 17 Mar.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, async_sessionmaker

from src.models.coaching import Analysis, KnowledgeBase
from src.services import (
    coach_policy,
    morning_analysis,
    post_flexibility_analysis,
    post_strength_analysis,
    post_walk_analysis,
    post_workout_analysis,
)
from src.services.brief_app_sections import app_call
from src.services.brief_check import MISS_CALL_TOO_LONG, check_brief
from src.services.daily_loop_envelope import _serialize_analysis
from src.services.disruption_cause import (
    CAUSE_LINE,
    cause_line,
    place_cause_line,
    strip_cause_line,
)
from src.services.plain_words_repair import finish_brief, plain_dates
from src.services.post_strength_analysis import morning_resting_heart_rate
from src.services.recorded_disruptions import (
    BASIS_HOLIDAY,
    BASIS_NOTE,
    READ_LOOKBACK_DAYS,
    SETTLE_DAYS,
    RecordedDisruption,
    RecordedDisruptions,
)
from src.services.verdict_grading import DomainRating, SignalReading

FIRST_AWAY = date(2026, 3, 3)
LAST_AWAY = date(2026, 3, 9)
HOME_DAY = date(2026, 3, 10)

HOLIDAY = RecordedDisruption(
    reason="holiday",
    start_date=date(2026, 3, 2),
    end_date=LAST_AWAY,
    first_morning=FIRST_AWAY,
    last_morning=LAST_AWAY,
    basis=BASIS_HOLIDAY,
)
JOURNEY_HOME = RecordedDisruption(
    reason="travel",
    start_date=HOME_DAY,
    end_date=HOME_DAY,
    first_morning=HOME_DAY,
    last_morning=HOME_DAY,
    basis=BASIS_NOTE,
)


def _record(as_of: date, *items: RecordedDisruption) -> dict[str, Any]:
    return RecordedDisruptions(
        window_start=as_of - timedelta(days=27), as_of=as_of, items=items
    ).to_packet()


def _signal(name: str, rating: str = "mild", streak: int | None = None) -> SignalReading:
    domain = (
        "sleep"
        if name.startswith(("sleep", "total"))
        else "load"
        if name in {"acwr", "recovery_time", "yesterday_load"}
        else "subjective"
        if name in {"feel", "notes_feel"}
        else "autonomic"
    )
    return SignalReading(
        domain=domain,
        signal=name,
        rating=rating,  # type: ignore[arg-type]
        value=40.0,
        reference=None,
        reason="invented",
        streak=streak,
    )


def _graded(*signals: SignalReading) -> dict[str, Any]:
    by_domain: dict[str, list[SignalReading]] = {}
    for item in signals:
        by_domain.setdefault(item.domain, []).append(item)
    domains = [
        DomainRating(
            domain=name,
            rating="marked" if any(s.rating == "marked" for s in items) else "mild",
            signals=tuple(items),
        ).to_packet()
        for name, items in by_domain.items()
    ]
    return {"status": "Amber", "summary": "Invented reason.", "domains": domains}


def _packet(
    as_of: date,
    *signals: SignalReading,
    items: tuple[RecordedDisruption, ...] = (HOLIDAY, JOURNEY_HOME),
    insufficient: bool = False,
    call_key: str = "take_the_edge_off",
) -> dict[str, Any]:
    acute = {"dataSufficiency": {"status": "insufficient_data" if insufficient else "ok"}}
    return {
        "subjectDate": as_of.isoformat(),
        "verdict": {
            "status": "Amber",
            "engine": "graded",
            "graded": _graded(*signals),
            "acutePhysiology": acute,
        },
        "recordedDisruptions": _record(as_of, *items),
        "todaysCall": {
            "key": call_key,
            "headline": "Take the edge off",
            "readingWords": "Some fatigue",
            "line": "Ease the hard parts.",
        },
    }


# -- 404.2: the line ---------------------------------------------------------------------------


def test_the_line_names_the_holiday_and_the_journey_homes_settle_date() -> None:
    day = date(2026, 3, 12)
    packet = _packet(
        day,
        _signal("hrv_7_day_persistent", "marked", streak=10),
        _signal("resting_hr_two_mornings"),
    )

    assert cause_line(packet) == (
        "Your holiday is the most likely reason your HRV and resting heart rate are off; "
        "both should be back in your usual range by 17 Mar."
    )


def test_one_number_and_three_numbers_have_their_own_words() -> None:
    day = date(2026, 3, 12)
    one = _packet(day, _signal("hrv_overnight"))
    three = _packet(
        day, _signal("sleep_score"), _signal("resting_hr"), _signal("hrv_7_day", "marked")
    )

    assert cause_line(one) == (
        "Your holiday is the most likely reason your HRV is off; it should be back in your "
        "usual range by 17 Mar."
    )
    assert cause_line(three) == (
        "Your holiday is the most likely reason your HRV, resting heart rate and sleep are off; "
        "all three should be back in your usual range by 17 Mar."
    )


def test_it_is_said_while_he_is_away_too() -> None:
    day = date(2026, 3, 5)
    packet = _packet(day, _signal("hrv_7_day_persistent", streak=3), items=(HOLIDAY,))

    assert cause_line(packet) == (
        "Your holiday is the most likely reason your HRV is off; it should be back in your "
        "usual range by 16 Mar."
    )


def test_a_trip_with_no_holiday_is_his_travelling() -> None:
    day = date(2026, 3, 11)
    packet = _packet(day, _signal("resting_hr"), items=(JOURNEY_HOME,))

    assert cause_line(packet) == (
        "Your travelling is the most likely reason your resting heart rate is off; it should "
        "be back in your usual range by 17 Mar."
    )


def test_a_dip_that_began_before_he_went_away_is_not_named() -> None:
    day = date(2026, 3, 12)
    # A run of 11 mornings to 12 Mar began on 2 Mar, the day before his first morning away.
    before = _signal("hrv_7_day_persistent", "marked", streak=11)

    assert cause_line(_packet(day, before)) is None
    assert cause_line(_packet(day, before, _signal("sleep_score"))) == (
        "Your holiday is the most likely reason your sleep is off; it should be back in your "
        "usual range by 17 Mar."
    )
    # Ten mornings began on 3 Mar, his first morning away: named.
    assert cause_line(_packet(day, _signal("hrv_7_day_persistent", streak=10))) is not None


def test_the_resting_heart_rates_two_mornings_began_yesterday() -> None:
    assert cause_line(_packet(FIRST_AWAY, _signal("resting_hr_two_mornings"))) is None
    assert cause_line(_packet(FIRST_AWAY, _signal("resting_hr"))) is not None


def test_no_line_after_the_settle_date_or_before_the_first_morning() -> None:
    week = _signal("hrv_7_day_persistent", "marked", streak=15)

    assert cause_line(_packet(date(2026, 3, 17), week)) is not None
    assert (
        cause_line(_packet(date(2026, 3, 18), _signal("hrv_7_day_persistent", streak=16))) is None
    )
    assert cause_line(_packet(date(2026, 3, 2), _signal("hrv_overnight"))) is None


def test_one_nights_reading_counts_for_his_first_three_mornings_home_only() -> None:
    # Home on 10 Mar (the journey home), so 13 Mar is the third morning after it.
    assert cause_line(_packet(date(2026, 3, 13), _signal("hrv_overnight"))) is not None
    assert cause_line(_packet(date(2026, 3, 14), _signal("hrv_overnight"))) is None
    assert cause_line(_packet(date(2026, 3, 14), _signal("sleep_score"))) is None
    # Two mornings running that began on the third morning home still count; a day later
    # they began on the fourth.
    assert cause_line(_packet(date(2026, 3, 14), _signal("resting_hr_two_mornings"))) is not None
    assert cause_line(_packet(date(2026, 3, 15), _signal("resting_hr_two_mornings"))) is None
    # His 7-day average holds the nights away for the whole week.
    assert cause_line(
        _packet(
            date(2026, 3, 14), _signal("hrv_overnight"), _signal("hrv_7_day_persistent", streak=12)
        )
    ) == (
        "Your holiday is the most likely reason your HRV is off; it should be back in your "
        "usual range by 17 Mar."
    )


def test_a_weeks_average_with_no_streak_counts_from_its_oldest_night() -> None:
    # On the second morning away the average still holds five nights from before.
    assert cause_line(_packet(date(2026, 3, 4), _signal("hrv_7_day"), items=(HOLIDAY,))) is None
    # On the seventh morning away every night it holds was away.
    assert cause_line(_packet(date(2026, 3, 9), _signal("hrv_7_day"), items=(HOLIDAY,))) is not None


def test_only_his_hrv_resting_heart_rate_and_sleep_are_named() -> None:
    day = date(2026, 3, 12)
    others = (
        _signal("acwr", "marked"),
        _signal("yesterday_load"),
        _signal("feel"),
        _signal("notes_feel"),
        _signal("recovery_time"),
    )

    assert cause_line(_packet(day, *others)) is None
    assert cause_line(_packet(day, *others, _signal("total_sleep"))) == (
        "Your holiday is the most likely reason your sleep is off; it should be back in your "
        "usual range by 17 Mar."
    )


def test_the_catch_up_after_a_holiday_already_names_it() -> None:
    day = date(2026, 3, 12)

    assert cause_line(_packet(day, _signal("hrv_7_day_catching_up"))) is None
    assert cause_line(_packet(day, _signal("hrv_7_day_catching_up_dip"))) is not None


def test_illness_and_alcohol_stay_with_the_brief_rule() -> None:
    day = date(2026, 3, 12)
    ill = RecordedDisruption(
        reason="illness",
        start_date=day,
        end_date=day,
        first_morning=day,
        last_morning=day,
        basis=BASIS_NOTE,
    )
    drink = RecordedDisruption(
        reason="alcohol",
        start_date=day,
        end_date=day,
        first_morning=day,
        last_morning=day,
        basis=BASIS_NOTE,
    )

    assert cause_line(_packet(day, _signal("hrv_overnight"), items=(ill, drink))) is None


def test_two_separate_spells_away_leave_it_to_the_brief() -> None:
    later = RecordedDisruption(
        reason="travel",
        start_date=date(2026, 3, 14),
        end_date=date(2026, 3, 14),
        first_morning=date(2026, 3, 14),
        last_morning=date(2026, 3, 14),
        basis=BASIS_NOTE,
    )
    day = date(2026, 3, 15)
    # A dip in his 7-day average that began on his first morning away, which the holiday
    # alone would explain: with a second trip on the same morning, the app cannot say which.
    week = _signal("hrv_7_day_persistent", "marked", streak=13)

    assert cause_line(_packet(day, week, items=(HOLIDAY,))) is not None
    assert cause_line(_packet(day, week, items=(HOLIDAY, later))) is None


def test_a_morning_that_could_not_be_judged_or_was_not_graded_has_none() -> None:
    day = date(2026, 3, 12)
    insufficient = _packet(day, _signal("hrv_overnight"), insufficient=True)
    ladder = _packet(day, _signal("hrv_overnight"))
    ladder["verdict"].pop("graded")

    assert cause_line(insufficient) is None
    assert cause_line(ladder) is None
    assert cause_line({}) is None


def test_every_line_the_app_writes_is_the_signed_off_form() -> None:
    day = date(2026, 3, 12)
    cases = [
        _packet(day, _signal("hrv_overnight")),
        _packet(day, _signal("hrv_overnight"), _signal("resting_hr")),
        _packet(day, _signal("hrv_overnight"), _signal("resting_hr"), _signal("sleep_score")),
        _packet(day, _signal("resting_hr"), items=(JOURNEY_HOME,)),
    ]
    for packet in cases:
        line = cause_line(packet)
        assert line is not None
        assert CAUSE_LINE.fullmatch(line), line
    draft = (
        coach_policy.__file__.rsplit("/apps/", 1)[0]
        + "/docs/drafts/2026-12-07-batch-404-wording.md"
    )
    with open(draft, encoding="utf-8") as handle:
        words = handle.read()
    for quoted in re.findall(r"^> (.+)$", words, flags=re.MULTILINE):
        assert CAUSE_LINE.fullmatch(quoted), quoted


# -- 404.2: where it goes ------------------------------------------------------------------------

DAY = date(2026, 3, 12)
DUE = _packet(DAY, _signal("hrv_7_day_persistent", "marked", streak=10))
LINE = cause_line(DUE)
BRIEF = (
    "## Today's call\n\n"
    "Take the edge off · Some fatigue\n\n"
    "Your 7-day HRV is below your usual. Because it has stayed low, today's hard intervals "
    "come down a zone. Tonight: keep the last hour quiet.\n\n"
    "## Sleep and recovery\n\nYou slept well.\n"
)


def test_the_line_goes_straight_after_the_calls_first_line() -> None:
    placed = place_cause_line(DUE, BRIEF)

    assert placed == BRIEF.replace(
        "Take the edge off · Some fatigue\n\n",
        f"Take the edge off · Some fatigue\n\n{LINE}\n\n",
    )
    assert place_cause_line(DUE, placed) == placed
    assert strip_cause_line(placed) == BRIEF


def test_a_morning_it_is_not_due_carries_no_copy() -> None:
    not_due = _packet(date(2026, 3, 20), _signal("hrv_overnight"))
    stale = place_cause_line(DUE, BRIEF)

    assert place_cause_line(not_due, stale) == BRIEF
    assert place_cause_line(not_due, BRIEF) == BRIEF


def test_a_brief_with_no_call_heading_is_left_alone() -> None:
    text = "## Sleep and recovery\n\nYou slept well.\n"

    assert place_cause_line(DUE, text) == text


@pytest.mark.asyncio
async def test_finishing_the_brief_places_it_after_everything_else() -> None:
    finished, repaired = await finish_brief(DUE, BRIEF, call=None)

    assert repaired == {"attempted": False}
    assert f"Take the edge off · Some fatigue\n\n{LINE}\n\n" in finished
    again, _ = await finish_brief(DUE, finished, call=None)
    assert again == finished


@pytest.mark.asyncio
async def test_the_repair_never_sees_the_line() -> None:
    seen: list[str] = []

    async def call(system: str, user: str) -> str:
        seen.append(user)
        return BRIEF.replace("Tonight", "Tonight")

    long_call = BRIEF.replace(
        "Tonight: keep the last hour quiet.",
        "Tonight: keep the last hour quiet. " + "More words here. " * 40,
    )
    finished, _ = await finish_brief(DUE, place_cause_line(DUE, long_call), call=call)

    assert seen, "the long call should have been sent for repair"
    assert all(LINE not in text for text in seen)
    assert LINE is not None and LINE in finished


def test_the_check_reads_the_call_without_it() -> None:
    plain = check_brief(DUE, BRIEF)
    placed = check_brief(DUE, place_cause_line(DUE, BRIEF))

    assert placed.call_words == plain.call_words
    assert placed.misses == plain.misses


def test_the_apps_own_call_stays_the_apps_with_the_line_in_it() -> None:
    rest = _packet(DAY, _signal("hrv_7_day_persistent", "marked", streak=10), call_key="rest_day")
    rest["todaysCall"] |= {"headline": "Rest day", "readingWords": "Still recovering"}
    rest["verdict"]["graded"]["summary"] = "One thing is clearly off: invented."
    own = app_call(rest)
    assert own is not None
    brief = f"## Today's call\n\n{own}\n\n## Sleep and recovery\n\nFine.\n"

    placed = place_cause_line(rest, brief)
    check = check_brief(rest, placed)

    assert LINE is not None and LINE in placed
    assert MISS_CALL_TOO_LONG not in check.misses
    assert check.missing_openings == ()


# -- 404.2: Home ---------------------------------------------------------------------------------


def _analysis(packet: dict[str, Any]) -> Analysis:
    return Analysis(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        analysis_type="morning",
        subject_date=DAY,
        generated_at_utc=datetime(2026, 3, 12, 7, 0, tzinfo=UTC),
        prompt_version=morning_analysis.PROMPT_VERSION,
        model_name="claude-sonnet-5",
        verdict="amber",
        context_packet={**packet, "plannedWorkouts": []},
        output_markdown="",
        raw_response={},
    )


def test_home_is_sent_the_line_beside_the_reason() -> None:
    due = _serialize_analysis(_analysis(DUE), in_plan_week=True)
    not_due = _serialize_analysis(
        _analysis(_packet(date(2026, 3, 20), _signal("hrv_overnight"))), in_plan_week=True
    )

    assert due.verdictSummary == "Invented reason."
    assert due.verdictCause == LINE
    assert not_due.verdictCause is None


# -- 404.3: the reads ----------------------------------------------------------------------------

READS = (
    post_workout_analysis,
    post_walk_analysis,
    post_strength_analysis,
    post_flexibility_analysis,
)


def test_every_read_is_told_the_rule_and_its_version_moved() -> None:
    versions = {
        post_workout_analysis: "post-workout-analysis-v22-2026-12-07",
        post_walk_analysis: "post-walk-analysis-v8-2026-12-07",
        post_strength_analysis: "post-strength-analysis-v11-2026-12-07",
        post_flexibility_analysis: "post-flexibility-analysis-v8-2026-12-07",
    }
    for module in READS:
        assert coach_policy.READ_DISRUPTION_RULE in module.SYSTEM_PROMPT, module.__name__
        assert module.PROMPT_VERSION == versions[module]


def test_the_read_rule_keeps_the_briefs_substance() -> None:
    rule = " ".join(coach_policy.READ_DISRUPTION_RULE.split())

    for words in (
        "say first and plainly that the disruption is the most likely cause",
        "settle by settleBy, giving the date as a day and a short month, such as 11 Dec",
        "his journey home: the two are one trip, his holiday, settling by the later settleBy",
        "never as a rule, a window or a settling period the app applies",
        "never name a disruption the record does not hold",
        "it never changes a figure, a range or how the session compares with the plan",
    ):
        assert words in rule


def test_a_read_looks_back_far_enough_for_every_settle_date() -> None:
    assert READ_LOOKBACK_DAYS == SETTLE_DAYS


async def _player_away(session: Any) -> Any:
    from tests.test_batch_382_internal_words import _ride

    player, activity = await _ride(session)
    session.add(
        KnowledgeBase(
            user_id=player.id,
            section="holiday_windows",
            content={
                "windows": [
                    {
                        "startDate": "2025-12-24",
                        "endDate": "2025-12-30",
                        "pausedAtUtc": "2025-12-20T10:00:00+00:00",
                        "resumedAtUtc": None,
                    }
                ]
            },
            is_active=True,
            version=1,
        )
    )
    await session.commit()
    return player, activity


@pytest.mark.asyncio
async def test_a_stored_read_was_given_the_holiday(db_conn: AsyncConnection) -> None:
    from tests.test_batch_382_internal_words import _LeakyRideClient

    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player, activity = await _player_away(session)

        result = await post_workout_analysis.PostWorkoutAnalysisService(session).generate_and_store(
            player, activity, client=_LeakyRideClient(), repair_call=None
        )

        record = result.analysis.context_packet["recordedDisruptions"]
        assert record["asOf"] == "2026-01-01"
        assert [(item["reason"], item["settleBy"]) for item in record["items"]] == [
            ("holiday", "2026-01-06")
        ]


# -- 404.6: a read never shows a date in figures -------------------------------------------------
# The 7 Dec dry run of the reads on 404's prompts gave a settle date as the record stores it
# ("through 2026-12-11") and called a holiday with its journey home "travel". Dates invented.


def test_a_date_in_figures_is_written_as_a_day_and_a_month() -> None:
    assert plain_dates("It should settle by 2026-03-12.") == (
        "It should settle by 12 Mar.",
        ["2026-03-12"],
    )
    assert plain_dates("(through 2026-03-12), then 2027-01-05") == (
        "(through 12 Mar), then 5 Jan",
        ["2026-03-12", "2027-01-05"],
    )


def test_anything_that_is_not_a_plain_date_is_left_alone() -> None:
    for text in (
        "It should settle by 12 Mar.",
        "Synced at 2026-03-12T07:10:00Z.",
        "Not a date: 2026-13-40.",
        "A range 2026-03-10-2026-03-12 stays.",
        "Ride 12026-03-12 stays.",
    ):
        assert plain_dates(text) == (text, [])


class _DatedRideClient:
    async def generate(self, *, context_packet: dict[str, Any], user_prompt: str) -> Any:
        from src.services.post_workout_analysis import ClaudeGenerationResult

        return ClaudeGenerationResult(
            output_markdown=(
                "Your heart rate ran a little high for this ride. Your holiday is the most "
                "likely reason, and it should settle by 2026-01-06."
            ),
            raw_response={"id": "msg_test", "model": "claude-test", "content": []},
            model_name="claude-test",
        )


@pytest.mark.asyncio
async def test_a_stored_read_says_the_date_in_words(db_conn: AsyncConnection) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player, activity = await _player_away(session)

        result = await post_workout_analysis.PostWorkoutAnalysisService(session).generate_and_store(
            player, activity, client=_DatedRideClient(), repair_call=None
        )

        assert result.analysis.output_markdown.endswith("it should settle by 6 Jan.")
        assert result.analysis.raw_response["plainDates"] == ["2026-01-06"]


# -- 404.4: the strength read's morning resting heart rate ---------------------------------------


def _morning(value: Any, median: Any = 44, low: Any = 43, high: Any = 45) -> dict[str, Any]:
    row = {
        "metricKey": "resting_heart_rate_bpm",
        "currentValue": value,
        "baselineMedian": median,
        "lowerQuartile": low,
        "upperQuartile": high,
    }
    return {"metricsVsBaselines": [{"metricKey": "hrv_7_day_avg_ms"}, row]}


def test_this_mornings_resting_heart_rate_is_the_briefs() -> None:
    assert morning_resting_heart_rate(_morning(48)) == {
        "valueBpm": 48,
        "usualBpm": 44,
        "usualRangeBpm": [43, 45],
        "position": "above_usual",
    }
    assert morning_resting_heart_rate(_morning(45))["position"] == "within_usual"
    assert morning_resting_heart_rate(_morning(42))["position"] == "below_usual"
    assert morning_resting_heart_rate(_morning(44.5, 43.5, 42.5, 44.5)) == {
        "valueBpm": 45,
        "usualBpm": 44,
        "usualRangeBpm": [43, 45],
        "position": "within_usual",
    }


def test_no_brief_or_no_usual_says_so() -> None:
    assert morning_resting_heart_rate(None) == {"position": "no_reading"}
    assert morning_resting_heart_rate({"metricsVsBaselines": []}) == {"position": "no_reading"}
    assert morning_resting_heart_rate(_morning(None)) == {"position": "no_reading"}
    assert morning_resting_heart_rate(_morning(48, None)) == {
        "valueBpm": 48,
        "position": "no_usual",
    }


def test_resting_heart_rate_is_still_never_the_sessions_yardstick() -> None:
    prompt = " ".join(post_strength_analysis.SYSTEM_PROMPT.split())

    assert "never judge it against resting heart rate" in prompt
    assert "It is never a yardstick for the session's heart rate." in prompt
    assert "`morningRestingHeartRate`" in prompt

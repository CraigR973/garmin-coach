"""Batch 416: the coach is given this morning as Home has it, and every usual range.

* Today's call, the readings outside his usual range in the brief's words and the ones
  inside it, and the move he can still take: the same rule Home uses, so the two agree.
* Every measure that has a usual range, a row each. It had been four of them, in a block the
  prompt calls complete.
* v36 of the prompt: one recommendation and then why, and no all clear while a reading is off.

Every morning, figure and sentence here is invented.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.config import settings
from src.models.coaching import Analysis, BriefMessage, MetricBaseline, PlannedWorkout
from src.models.profile import Profile
from src.services import brief_chat
from src.services.admin_alerts import EMAIL_SUBJECTS, KIND_BRIEF_CHECK
from src.services.brief_chat import (
    ALL_CLEAR_RULE,
    FINAL_REPLY_RULE,
    ONE_RECOMMENDATION_RULE,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    AnthropicBriefChatClient,
    BriefChatService,
)
from src.services.chat_context import (
    _DROP_ORDER,
    APP_STATE_CHAR_BUDGET,
    PERSONAL_BASELINE_COLUMNS,
    ChatContextService,
    CoachOrigin,
    _apply_char_budget,
    personal_baseline_rows,
)
from src.services.chat_this_morning import (
    THIS_MORNING_MEANING,
    describe_morning,
    load_this_morning,
)
from src.services.coach_policy import internal_vocabulary_hits
from src.services.executable_coaching import ExecutableCoachingService
from src.services.move_offer import MoveOffer
from src.services.todays_call import call_without_move, todays_call
from tests.test_batch_313_todays_call import VO2, Z2, _packet
from tests.test_batch_335_swap_replay import SAT, THU, _easy_z2, _seed, _sweet_spot
from tests.test_batch_415_move_offer import _home, _morning
from tests.test_batch_415_suggested_moves import WED, _rest_day, _with_move, _workout
from tests.test_batch_416_answer_check import READINGS, _lookups, _reading, _said
from tests.test_coach_tool_loop import _Scripted
from tests.test_executable_coaching import _FakeIntervalsClient

ASKED = datetime(2032, 6, 10, 9, 30)


def _with_readings(packet: dict[str, Any], *readings: dict[str, Any]) -> dict[str, Any]:
    packet["metricsVsBaselines"] = list(readings) if readings else list(READINGS)
    return packet


def _unranged(name: str, label: str, value: float | None, why: str | None = None) -> dict[str, Any]:
    """A reading with nothing to set it against, or no reading at all."""
    return {"metricKey": name, "label": label, "currentValue": value, "unavailableReason": why}


def _offered(packet: dict[str, Any]) -> tuple[dict[str, Any], MoveOffer]:
    """A stored morning that leads with a move, and that move while it can be taken."""
    packet["todaysCall"] = todays_call(packet).to_packet()
    swap = packet["verdict"]["swapSuggestion"]
    hard_day = date.fromisoformat(swap["hardDate"])
    hard = _workout(hard_day, "bike_vo2", swap["hardTitle"])
    easy = _workout(
        date.fromisoformat(swap["moveToDate"]), "bike_endurance", swap["bringForwardTitle"]
    )
    return packet, MoveOffer(
        hard=hard, hard_date=hard_day, brought_forward=easy, move_to_date=easy.workout_date
    )


# -- the readings --------------------------------------------------------------------------


def test_the_readings_are_split_by_the_metrics_lists_own_rule() -> None:
    packet = _with_readings(
        _packet("Green", (Z2, "as_planned")),
        *READINGS,
        _unranged("average_respiration", "Average respiration", None, "not recorded last night"),
        _unranged("average_spo2_pct", "Average Pulse Ox", 96),
    )

    state = describe_morning(packet).state

    assert state["outsideHisUsualRange"] == [
        "This morning. Resting heart rate: 53 bpm, against your usual 50 bpm and just above "
        "your usual range of 48–52 bpm.",
        "This morning. Training readiness: 31, against your usual 64 and below your usual range "
        "of 55–73.",
        "Last night. Body Battery charge: 40, against your usual 58 and below your usual range "
        "of 50–66.",
    ]
    assert state["insideHisUsualRange"] == ["Sleep score", "7-day average HRV"]
    # No reading, or nothing to set one against: said, so neither reads as "inside".
    assert state["notCompared"] == ["Average respiration", "Average Pulse Ox"]


def test_a_quiet_morning_is_said_whole() -> None:
    packet = _with_readings(_packet("Green", (Z2, "as_planned")), *READINGS[:2])
    morning = describe_morning(packet)
    assert morning.off == ()
    assert morning.state == {
        "todaysCall": {
            "headline": "Green light",
            "readingWords": "Recovered",
            "line": (
                "You're recovered. Today's session is on as written. Keep the easy riding easy."
            ),
        },
        "outsideHisUsualRange": [],
        "insideHisUsualRange": ["Sleep score", "7-day average HRV"],
        "moveOnOffer": None,
        "meaning": THIS_MORNING_MEANING,
    }


@pytest.mark.parametrize(
    "packet",
    [
        None,
        [],
        "a morning",
        {},
        {"metricsVsBaselines": "none"},
        {"metricsVsBaselines": [None, 3, "x", {}, {"metricKey": None}, {"metricKey": "x"}]},
        {"todaysCall": "Green light", "verdict": "Green"},
        {"verdict": {"graded": None, "swapSuggestion": "tomorrow"}, "plannedWorkouts": "x"},
    ],
    ids=["none", "a list", "text", "empty", "text rows", "odd rows", "text call", "odd verdict"],
)
def test_an_odd_stored_morning_never_breaks_a_question(packet: Any) -> None:
    morning = describe_morning(packet)
    assert morning.off == ()
    assert morning.state["todaysCall"]["headline"]
    assert morning.state["moveOnOffer"] is None


# -- the call and the move -------------------------------------------------------------------


def test_the_call_leads_with_the_move_while_he_can_take_it() -> None:
    packet, offer = _offered(_with_move(_packet("Amber", (VO2, "ease_hard"))))

    offered = describe_morning(packet, offer=offer).state
    assert offered["todaysCall"]["headline"] == "Swap recommended"
    assert offered["moveOnOffer"] == {
        "session": "VO2 5 x 4",
        "from": "Tuesday 8 Jun",
        "to": "Saturday 12 Jun",
        "bringForward": "Easy Zone 2",
    }

    # Taken, or gone: the call is the morning's own, as Home has it.
    taken = describe_morning(packet).state
    assert taken["todaysCall"]["headline"] == "Take the edge off"
    assert taken["moveOnOffer"] is None


def test_a_later_days_move_is_a_sentence_of_the_call_only_while_it_is_open() -> None:
    packet, offer = _offered(_with_move(_rest_day(), on=WED))
    offered = describe_morning(packet, offer=offer).state["todaysCall"]
    assert offered["headline"] == "Rest day"
    assert offered["weekMove"] == (
        "One for the week: swap tomorrow's hard session with Saturday's easy ride."
    )
    taken = describe_morning(packet).state["todaysCall"]
    assert taken == {key: value for key, value in offered.items() if key != "weekMove"}


def test_home_and_the_coach_take_a_move_out_of_the_call_by_one_rule() -> None:
    fatigue = _packet("Amber", (VO2, "ease_hard"))
    plain = todays_call(fatigue).to_packet()
    packet, _ = _offered(_with_move(_packet("Amber", (VO2, "ease_hard"))))
    assert packet["todaysCall"]["headline"] == "Swap recommended"
    assert call_without_move(packet, packet["todaysCall"]) == plain
    # A call with no move in it comes back as it was, word for word.
    assert call_without_move(fatigue, plain) == plain


def test_what_the_week_page_says_is_added_only_when_it_says_something() -> None:
    line = "No VO2 session this week."
    packet = _packet("Green", (Z2, "as_planned"))
    assert describe_morning(packet, week_line=line).state["weekPage"] == line
    assert "weekPage" not in describe_morning(packet, week_line=None).state


def test_the_section_explains_every_part_of_itself_in_plain_words() -> None:
    packet, offer = _offered(_with_move(_packet("Amber", (VO2, "ease_hard"))))
    state = describe_morning(
        _with_readings(packet, *READINGS, {"metricKey": "x", "label": "Something new"}),
        offer=offer,
        week_line="No VO2 session this week.",
    ).state
    assert set(state) == {
        "todaysCall",
        "outsideHisUsualRange",
        "insideHisUsualRange",
        "notCompared",
        "moveOnOffer",
        "weekPage",
        "meaning",
    }
    for key in set(state) - {"meaning"}:
        assert f"`{key}`" in state["meaning"], key
    said = [*state["outsideHisUsualRange"], *map(str, state["todaysCall"].values())]
    assert not [line for line in said if internal_vocabulary_hits(line)]


# -- his usual ranges --------------------------------------------------------------------------


def _range(key: str, label: str, usual: float, low: float, high: float) -> MetricBaseline:
    return MetricBaseline(
        user_id=uuid.uuid4(),
        metric_key=key,
        metric_label=label,
        source="garmin",
        sample_count=60,
        median_value=usual,
        mean_value=usual + 0.123,
        lower_quartile_value=low,
        upper_quartile_value=high,
        window_start_date=date(2032, 3, 16),
        window_end_date=date(2032, 6, 8),
    )


def test_every_measure_with_a_usual_range_is_given_in_the_order_he_reads_them() -> None:
    ranges = personal_baseline_rows(
        [
            _range("rem_sleep_pct", "REM sleep", 11.25, 8.04, 14.92),
            _range("something_new", "Something new", 7, 6, 8),
            _range("readiness_score", "Training readiness", 64.4, 55.2, 72.9),
            _range("hrv_7_day_avg_ms", "7-day average HRV", 51.4, 48.3, 54.8),
            _range("sleep_score", "Sleep score", 77, 70, 84),
        ]
    )
    assert ranges["columns"] == list(PERSONAL_BASELINE_COLUMNS)
    # As the brief prints them: whole, with the range rounded inwards, or to one decimal,
    # a half up. Each with what it is in.
    assert ranges["rows"] == [
        ["Sleep score", 77, 70, 84, 60],
        ["7-day average HRV (ms)", 51, 49, 54, 60],
        ["Training readiness", 64, 56, 72, 60],
        ["REM sleep (% of measured sleep)", 11.3, 8, 14.9, 60],
        ["Something new", 7, 6, 8, 60],
    ]
    assert (ranges["fromDate"], ranges["toDate"]) == ("2032-03-16", "2032-06-08")


def test_no_ranges_yet_is_an_empty_list_not_a_missing_one() -> None:
    ranges = personal_baseline_rows([])
    assert (ranges["rows"], ranges["fromDate"], ranges["toDate"]) == ([], None, None)
    assert "every measure that has one" in ranges["meaning"]


def test_this_morning_is_never_dropped_for_length() -> None:
    assert "thisMorning" not in _DROP_ORDER
    morning = describe_morning(_with_readings(_packet("Green", (Z2, "as_planned")))).state
    filler = [{"id": str(index), "blob": "x" * (APP_STATE_CHAR_BUDGET // 4)} for index in range(6)]
    state: dict[str, Any] = {
        "thisMorning": morning,
        "trends": {"bucket": "month", "recentWindows": [], "yearOnYear": {}},
        **{key: list(filler) for key in ("recentActivities", "latestReviews", "sleepHistory")},
        "knowledgeBase": {"sections": list(filler)},
        "omittedForLength": [],
    }
    _apply_char_budget(state)
    assert state["thisMorning"] == morning
    assert "knowledgeBase" in state["omittedForLength"]


# -- the prompt ----------------------------------------------------------------------------------


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_v36_opens_with_one_recommendation_that_follows_todays_call() -> None:
    assert PROMPT_VERSION == "coach-chat-v36-2026-12-29"
    assert SYSTEM_PROMPT.count(ONE_RECOMMENDATION_RULE) == 1
    rule = _flat(ONE_RECOMMENDATION_RULE)
    assert "open with one recommendation, said as yours" in rule
    assert "Then give the one reason that decides it." in rule
    assert "where it recommends a swap, recommend the swap" in rule
    assert "recommend the session as the call has it" in rule
    assert "never more than the call allows" in rule
    # The short form at the end of the instructions says the same.
    final = _flat(FINAL_REPLY_RULE)
    assert "that sentence is one recommendation, said as yours and starting from" in final
    for handing_back in ("if you'd rather", "if you want", "either way", "it's your call"):
        assert handing_back in rule and handing_back in final


def test_v36_never_calls_the_morning_clear_while_a_reading_is_off() -> None:
    assert SYSTEM_PROMPT.count(ALL_CLEAR_RULE) == 1
    rule, final = _flat(ALL_CLEAR_RULE), _flat(FINAL_REPLY_RULE)
    assert "A clear call is about today's session, not about every reading." in rule
    assert "Say the call is clear, then name what sits outside his usual range" in rule
    assert "while thisMorning's outsideHisUsualRange lists any, never say" in final


def test_v36_never_ends_on_something_it_is_about_to_do() -> None:
    prompt, final = _flat(SYSTEM_PROMPT), _flat(FINAL_REPLY_RULE)
    assert "never end on something you are about to check" in prompt
    assert "never end on something you are about to look up or check" in final
    assert "never say that you will: call it, then say you have" in prompt


def test_every_part_of_the_section_the_prompt_leans_on_is_there() -> None:
    packet, offer = _offered(_with_move(_packet("Amber", (VO2, "ease_hard"))))
    state = describe_morning(_with_readings(packet), offer=offer).state
    for name in ("outsideHisUsualRange", "moveOnOffer"):
        assert name in SYSTEM_PROMPT and name in state


def test_the_alert_says_a_coach_answer_can_miss_its_check_too() -> None:
    assert EMAIL_SUBJECTS[KIND_BRIEF_CHECK] == "A brief, a read or a coach answer missed its check"


# -- on real rows ---------------------------------------------------------------------------------


async def _seeded(
    db_conn: AsyncConnection, *, day: date = THU
) -> tuple[uuid.UUID, PlannedWorkout, PlannedWorkout, Analysis]:
    """An invented week, its rides sent the night before: a hard Thursday, an easy Saturday,
    and ``day``'s morning, which offers to swap them and has three readings outside his usual
    range."""
    user_id = uuid.uuid4()
    thursday, saturday = _sweet_spot(user_id, THU), _easy_z2(user_id, SAT)
    await _seed(db_conn, thursday, saturday)
    morning = _morning(day, thursday, saturday)
    _with_readings(morning.context_packet)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        await _rail(session).reconcile_deliveries(
            await _player(session, user_id), start_date=THU, end_date=SAT
        )
        session.add(morning)
        await session.commit()
    return user_id, thursday, saturday, morning


def _rail(session: AsyncSession) -> ExecutableCoachingService:
    return ExecutableCoachingService(session, intervals_client=_FakeIntervalsClient())


async def _player(session: AsyncSession, user_id: uuid.UUID) -> Profile:
    player = await session.get(Profile, user_id)
    assert player is not None
    return player


@pytest.mark.asyncio
@pytest.mark.parametrize("day", [THU, WED], ids=["today's move", "a later day's"])
async def test_the_coach_is_given_the_call_home_shows_before_and_after_he_moves_it(
    db_conn: AsyncConnection, day: date
) -> None:
    user_id, thursday, _, stored = await _seeded(db_conn, day=day)
    asked = datetime(day.year, day.month, day.day, 9, 30)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _player(session, user_id)
        morning = await session.get(Analysis, stored.id)
        assert morning is not None

        async def both() -> tuple[dict[str, Any], dict[str, Any]]:
            coach = await load_this_morning(session, player, today=day, as_of_utc=asked)
            home = await _home(session, player, morning, today=day)
            assert coach is not None
            return coach.state, home.todaysCall

        coach, home = await both()
        assert coach["moveOnOffer"] == {
            "session": thursday.title,
            "from": "Thursday 10 Jun",
            "to": "Saturday 12 Jun",
            "bringForward": "Easy Z2",
        }
        assert coach["todaysCall"] == {key: home[key] for key in coach["todaysCall"]}
        assert ("weekMove" in coach["todaysCall"]) is ("weekMove" in home) is (day == WED)

        await _rail(session).swap_day(player, planned_workout_id=thursday.id, target_date=SAT)

        coach, home = await both()
        assert coach["moveOnOffer"] is None
        assert coach["todaysCall"] == {key: home[key] for key in coach["todaysCall"]}
        assert "weekMove" not in coach["todaysCall"]
        assert len(coach["outsideHisUsualRange"]) == 3


@pytest.mark.asyncio
async def test_the_morning_read_is_todays_newest_as_of_the_question(
    db_conn: AsyncConnection,
) -> None:
    user_id, thursday, saturday, first = await _seeded(db_conn)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _player(session, user_id)
        later = _morning(THU, thursday, saturday)
        later.generated_at_utc = first.generated_at_utc + timedelta(minutes=30)
        _with_readings(later.context_packet, *READINGS[:2])
        session.add(later)
        await session.commit()

        async def off(at: datetime, *, today: date = THU) -> int | None:
            found = await load_this_morning(session, player, today=today, as_of_utc=at)
            return len(found.off) if found is not None else None

        # Before the first, between the two, and after the second.
        assert await off(first.generated_at_utc - timedelta(minutes=1)) is None
        assert await off(first.generated_at_utc) == 3
        assert await off(ASKED) == 0
        # Yesterday's morning is never today's.
        assert await off(ASKED + timedelta(days=1), today=THU + timedelta(days=1)) is None


@pytest.mark.asyncio
async def test_the_block_carries_the_morning_and_every_range(db_conn: AsyncConnection) -> None:
    user_id, *_ = await _seeded(db_conn)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        player = await _player(session, user_id)
        for key, label in (
            ("sleep_score", "Sleep score"),
            ("readiness_score", "Training readiness"),
            ("body_battery_charge", "Body Battery charge"),
        ):
            row = _range(key, label, 64, 55, 73)
            row.user_id = user_id
            session.add(row)
        await session.commit()

        context = await ChatContextService(session).build(
            player, None, asked_at_utc=ASKED, origin=CoachOrigin(kind="home")
        )

    assert context.this_morning is not None
    assert context.app_state["thisMorning"] == context.this_morning.state
    assert context.app_state["thisMorning"]["todaysCall"]["headline"] == "Swap recommended"
    assert [row[0] for row in context.app_state["personalBaselines"]["rows"]] == [
        "Sleep score",
        "Training readiness",
        "Body Battery charge",
    ]


@pytest.mark.asyncio
async def test_before_todays_morning_the_section_is_a_null(db_conn: AsyncConnection) -> None:
    user_id, *_ = await _seeded(db_conn)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        context = await ChatContextService(session).build(
            await _player(session, user_id),
            None,
            asked_at_utc=ASKED + timedelta(days=1),
            origin=CoachOrigin(kind="home"),
        )
    assert context.this_morning is None
    assert "thisMorning" in context.app_state and context.app_state["thisMorning"] is None


# -- the whole way through, with a scripted model ----------------------------------------------


@pytest.fixture
def alert(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr("src.services.anthropic_text.AsyncAnthropic", _Scripted)
    monkeypatch.setattr(settings, "suggestions_enabled", False)
    raised = Mock()
    monkeypatch.setattr(brief_chat, "admin_alert", raised)
    return raised


async def _ask(
    db_conn: AsyncConnection, question: str = "Should I still ride today?"
) -> tuple[BriefMessage, dict[str, Any]]:
    """The answer stored for him, and what was stored beside it."""
    user_id, *_ = await _seeded(db_conn)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        turn = await BriefChatService(session).ask(
            await _player(session, user_id),
            question=question,
            origin_kind="home",
            client=AnthropicBriefChatClient(api_key="test-key"),
            now=ASKED,
        )
        stored = await session.get(BriefMessage, turn.assistant_message.id)
        assert stored is not None
        return stored, dict(stored.generation_usage or {})


@pytest.mark.asyncio
async def test_a_wrong_all_clear_is_put_right_before_he_reads_it(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    right = "Make the swap. Readiness is 31 and Body Battery only charged to 40."
    _Scripted.load(_said("Ride it. Your readings are all clear today."), _said(right))

    stored, usage = await _ask(db_conn)

    assert stored.content == right
    assert usage["answerCheck"] == {"fault": "all_clear", "putRight": True}
    assert _Scripted.calls == 2
    alert.assert_not_called()
    # What the coach was told names the readings, from the same stored morning.
    note = _Scripted.payloads[1]["messages"][-1]["content"]
    assert "Training readiness: 31" in note and "Body Battery charge: 40" in note


@pytest.mark.asyncio
async def test_an_answer_still_wrong_reaches_him_and_craig_hears_of_it(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    first = "Ride it. Your readings are all clear today."
    _Scripted.load(_said(first), _said("Ride it. Everything looks normal today."))

    stored, usage = await _ask(db_conn)

    assert stored.content == first
    assert usage["answerCheck"] == {"fault": "all_clear", "putRight": False}
    alert.assert_called_once()
    assert alert.call_args.args[1] == "coach_answer_check_missed"
    told = alert.call_args.kwargs
    assert (told["kind"], told["fault"]) == (KIND_BRIEF_CHECK, "all_clear")
    # A code and an id: never a word of the conversation.
    assert first not in str(told) and told["message_id"] == str(stored.id)


@pytest.mark.asyncio
async def test_an_answer_that_ends_on_a_third_lookup_is_finished(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    whole = "Your sleep held up across both weeks. I couldn't check the ones before."
    _Scripted.load(
        _lookups("one"),
        _lookups("two"),
        _said("I'll check the weeks before that as well."),
        _said(whole),
    )
    stored, usage = await _ask(db_conn, "Did my sleep slip in the last block?")
    assert stored.content == whole
    assert usage["answerCheck"] == {"fault": "unfinished", "putRight": True}
    alert.assert_not_called()


@pytest.mark.asyncio
async def test_a_refused_word_is_rewritten_instead_of_costing_him_the_answer(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    _Scripted.load(_said("Your plannedWorkouts show an easy ride."), _said("Today's an easy ride."))
    stored, usage = await _ask(db_conn)
    assert stored.content == "Today's an easy ride."
    assert usage["answerCheck"] == {"fault": "refused_words", "putRight": True}


@pytest.mark.asyncio
async def test_an_ordinary_answer_costs_one_call_and_leaves_no_record(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    _Scripted.load(_said("Make the swap. Your legs need the easier day."))
    _, usage = await _ask(db_conn)
    assert _Scripted.calls == 1
    assert "answerCheck" not in usage
    alert.assert_not_called()


@pytest.mark.asyncio
async def test_a_promised_pass_on_is_sent_and_his_answer_is_left_as_written(
    db_conn: AsyncConnection,
    alert: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(brief_chat.operator_email, "route_ready", Mock(return_value=True))
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(brief_chat.operator_email, "send_pass_on", send)
    answer = "Ride the easy one. I can't see why the sets changed, so I'll flag it to Craig."
    _Scripted.load(_said(answer))

    stored, _ = await _ask(db_conn, "Why did my sets change?")

    assert stored.content == answer
    send.assert_awaited_once()
    assert "Why did my sets change?" not in str(send.await_args)


def test_a_better_reading_is_told_apart_from_a_worse_one() -> None:
    """Both are outside his usual range, so both are named; only the way each points differs."""
    lines = describe_morning(
        _with_readings(
            _packet("Green", (Z2, "as_planned")),
            _reading("sleep_score", "Sleep score", 93, 77, 70, 84),
            _reading("readiness_score", "Training readiness", 31, 64, 55, 73),
        )
    ).state["outsideHisUsualRange"]
    assert ["above" in lines[0], "below" in lines[1]] == [True, True]

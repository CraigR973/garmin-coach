"""A name that is not his is put right before he sees what the coach wrote (27 Dec 2026).

A stored ride read called him by somebody else's name. Nothing the read was given held that
name: it was the model's own slip, and nothing looked for one before the read was stored. The
four reads after exercise came first (Decision #540), then the morning brief and the weekly
and monthly reviews (Decision #541).

Every name, sentence and session here is invented. The stored-text tests failed on ``main``
first: the wrong name was stored as the model wrote it.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src.models.coaching import Activity, Analysis, ManualEntry, PlannedWorkout
from src.models.profile import Profile, UserRole
from src.services import morning_analysis, reviews
from src.services.dumbbell_line import PACKET_KEY as DUMBBELL_PACKET_KEY
from src.services.morning_analysis import build_morning_user_prompt
from src.services.plain_words_repair import OUTCOME_REPAIRED, RepairCall
from src.services.post_flexibility_analysis import PostFlexibilityAnalysisService
from src.services.post_strength_analysis import PostStrengthAnalysisService
from src.services.post_walk_analysis import PostWalkAnalysisService
from src.services.post_workout_analysis import PostWorkoutAnalysisService
from src.services.read_names import FIRST_NAMES, put_right_names
from src.services.reviews import PERIOD_MONTHLY, PERIOD_WEEKLY, ReviewService
from tests.test_batch_302_stored_morning import DAY, _stored, _writing_service

#: The four reads after exercise, with the kind of session each is written for.
READS = [
    pytest.param(PostWorkoutAnalysisService, "indoor_cycling", id="ride"),
    pytest.param(PostWalkAnalysisService, "walking", id="walk"),
    pytest.param(PostStrengthAnalysisService, "strength_training", id="strength"),
    pytest.param(PostFlexibilityAnalysisService, "yoga", id="stretching"),
]

WRONG = "A steady session. The snack window has closed — Deborah: have supper as normal."
RIGHT = "A steady session. The snack window has closed — Walter: have supper as normal."


class _Writes:
    """A model that writes the same read whatever it is given."""

    def __init__(self, text: str) -> None:
        self.text = text

    async def generate(self, *, context_packet: dict[str, Any], user_prompt: str) -> Any:
        return SimpleNamespace(
            output_markdown=self.text,
            raw_response={"id": "msg_test", "model": "claude-test", "content": []},
            model_name="claude-test",
        )


def _walter() -> Profile:
    return Profile(
        id=uuid.uuid4(),
        display_name="Walter",
        role=UserRole.admin,
        timezone="Europe/London",
        is_active=True,
    )


async def _session_done(
    session: AsyncSession, activity_type: str, notes: str | None = None
) -> tuple[Profile, Activity]:
    player = _walter()
    session.add(player)
    await session.flush()
    activity = Activity(
        user_id=player.id,
        garmin_activity_id=540001,
        activity_name="Session",
        activity_type=activity_type,
        start_utc=datetime(2026, 1, 1, 11, 0),
        duration_sec=1500,
        avg_heart_rate_bpm=101,
        raw_summary={},
    )
    session.add(activity)
    await session.flush()
    if notes is not None:
        session.add(
            ManualEntry(
                user_id=player.id,
                activity_id=activity.id,
                entry_date=datetime(2026, 1, 1).date(),
                entry_at_utc=datetime(2026, 1, 1, 12, 0),
                subjective_score=7,
                rpe=4,
                notes=notes,
            )
        )
    await session.commit()
    return player, activity


# -- What is stored: the reads after exercise --------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(("service", "activity_type"), READS)
async def test_a_stored_read_never_calls_him_by_another_name(
    db_conn: AsyncConnection, service: Any, activity_type: str
) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player, activity = await _session_done(session, activity_type)

        result = await service(session).generate_and_store(player, activity, client=_Writes(WRONG))

        assert result.analysis.output_markdown == RIGHT
        assert result.analysis.raw_response["wrongNames"] == ["Deborah"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("service", "activity_type"), READS)
async def test_a_friend_he_mentioned_keeps_their_name(
    db_conn: AsyncConnection, service: Any, activity_type: str
) -> None:
    # The name opens a line of his note, where the packet's text has "\n" straight before it.
    text = "Good to have Deborah along. A steady session."
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player, activity = await _session_done(
            session, activity_type, notes="Felt fine.\nDeborah came too."
        )

        result = await service(session).generate_and_store(player, activity, client=_Writes(text))

        assert result.analysis.output_markdown == text
        assert "wrongNames" not in result.analysis.raw_response


@pytest.mark.asyncio
async def test_a_read_with_no_wrong_name_is_stored_as_written(db_conn: AsyncConnection) -> None:
    text = "Nice work, Walter. A steady session."
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player, activity = await _session_done(session, "indoor_cycling")

        result = await PostWorkoutAnalysisService(session).generate_and_store(
            player, activity, client=_Writes(text)
        )

        assert result.analysis.output_markdown == text
        assert "wrongNames" not in result.analysis.raw_response


# -- What is stored: the morning brief ---------------------------------------------------------

CALL = "## Today's call\nGreen light · Recovered\n\n"


async def _brief_stored(
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    *,
    given: dict[str, Any] | None = None,
    repair: RepairCall | None = None,
) -> Analysis:
    morning = _stored(context_packet={**_stored().context_packet, **(given or {})})
    service, _session, _claims = _writing_service(monkeypatch, morning)
    await service.write_brief(_walter(), DAY, client=_Writes(text), repair_call=repair)
    return morning


@pytest.mark.asyncio
async def test_a_stored_brief_never_calls_him_by_another_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    brief = await _brief_stored(monkeypatch, CALL + "Keep today easy, Deborah.")

    assert brief.output_markdown == CALL + "Keep today easy, Walter."
    assert brief.raw_response["wrongNames"] == ["Deborah"]


@pytest.mark.asyncio
async def test_a_name_the_repair_puts_in_the_brief_is_put_right_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def repair(_system_prompt: str, _user_prompt: str) -> str:
        return CALL + "Keep today easy, Deborah. The ride is on as planned."

    brief = await _brief_stored(
        monkeypatch, CALL + "Keep today easy. The packet has the ride as planned.", repair=repair
    )

    assert brief.raw_response["plainWordsRepair"]["outcome"] == OUTCOME_REPAIRED
    assert brief.output_markdown == CALL + "Keep today easy, Walter. The ride is on as planned."
    assert brief.raw_response["wrongNames"] == ["Deborah"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "given",
    [
        pytest.param({"recentNotes": "Slept fine.\nDeborah came to stay."}, id="his note"),
        # The app writes some lines itself, from parts of the morning the model is not sent.
        pytest.param({DUMBBELL_PACKET_KEY: [{"title": "Deborah's circuit"}]}, id="the app's own"),
    ],
)
async def test_a_name_the_morning_holds_stays_in_the_brief(
    monkeypatch: pytest.MonkeyPatch, given: dict[str, Any]
) -> None:
    text = CALL + "Deborah's circuit can wait a day."
    brief = await _brief_stored(monkeypatch, text, given=given)

    assert brief.output_markdown == text
    assert "wrongNames" not in brief.raw_response


def test_the_model_is_not_sent_everything_the_app_writes_from() -> None:
    # Why the brief's whole morning counts as given, and not only what the model was sent.
    packet = {**_stored().context_packet, DUMBBELL_PACKET_KEY: [{"title": "Deborah's circuit"}]}
    assert "Deborah" not in build_morning_user_prompt(packet)
    assert "Deborah" in json.dumps(packet, default=str)


# -- What is stored: the weekly and monthly reviews --------------------------------------------

#: An ordinary week and month with nothing in them: what the model writes is all that matters.
AS_OF = date(2026, 1, 14)


@pytest.mark.asyncio
@pytest.mark.parametrize("period", [PERIOD_WEEKLY, PERIOD_MONTHLY])
async def test_a_stored_review_never_calls_him_by_another_name(
    db_conn: AsyncConnection, period: str
) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player = _walter()
        session.add(player)
        await session.commit()

        result = await ReviewService(session).run(
            player, period, as_of=AS_OF, client=_Writes("**Trends**\n- A calm spell, Deborah.")
        )

        assert result.review.output_markdown == "**Trends**\n- A calm spell, Walter."
        assert result.review.raw_response["wrongNames"] == ["Deborah"]


@pytest.mark.asyncio
async def test_a_name_the_repair_puts_in_a_review_is_put_right_too(
    db_conn: AsyncConnection,
) -> None:
    async def repair(_system_prompt: str, _user_prompt: str) -> str:
        return "**Trends**\n- Deborah, your usual sleep held."

    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player = _walter()
        session.add(player)
        await session.commit()

        result = await ReviewService(session).run(
            player,
            PERIOD_WEEKLY,
            as_of=AS_OF,
            client=_Writes("**Trends**\n- Your median sleep held."),
            repair_call=repair,
        )

        assert result.review.raw_response["plainWordsRepair"]["outcome"] == OUTCOME_REPAIRED
        assert result.review.output_markdown == "**Trends**\n- Walter, your usual sleep held."
        assert result.review.raw_response["wrongNames"] == ["Deborah"]


@pytest.mark.asyncio
async def test_a_name_in_next_weeks_plan_stays_in_the_review(db_conn: AsyncConnection) -> None:
    text = "**Next week**\n- Deborah's Loop is on Tuesday."
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player = _walter()
        session.add(player)
        await session.flush()
        session.add(
            PlannedWorkout(
                user_id=player.id,
                workout_date=date(2026, 1, 20),
                version=1,
                title="Deborah's Loop",
                workout_type="bike_endurance",
                status="planned",
                is_active=True,
                planned_duration_min=60,
            )
        )
        await session.commit()

        result = await ReviewService(session).run(
            player, PERIOD_WEEKLY, as_of=AS_OF, client=_Writes(text)
        )

        assert result.review.output_markdown == text
        assert "wrongNames" not in result.review.raw_response


# -- The check itself --------------------------------------------------------------------------


def _right(text: str, *, his_name: str = "Walter", given: tuple[str, ...] = ()) -> str:
    return put_right_names(text, his_name=his_name, given=given)[0]


@pytest.mark.parametrize(
    ("written", "stored"),
    [
        ("The window has closed — Deborah: eat as normal.", None),
        ("Deborah, that was steady.", None),
        ("Nice work getting it done, Deborah.", None),
        ("Hi Deborah. A good one.", None),
        ("**Deborah** · indoor ride", None),
        ("_Deborah_, a good one.", None),
        ("| Deborah | 40 min |", None),
        ("### Deborah\n\nA steady session.", None),
        ("Deborah rode 40 minutes.", None),
        ("That sits inside Deborah's usual range.", None),
        ("That sits inside Deborah’s Zone 2.", None),
        ("Well done, Deborah. Rest now, Colin.", "Well done, Walter. Rest now, Walter."),
    ],
)
def test_his_own_name_goes_wherever_the_wrong_one_stood(written: str, stored: str | None) -> None:
    assert _right(written) == (stored or written.replace("Deborah", "Walter"))


def test_the_names_replaced_are_listed_in_order() -> None:
    text = "Deborah, a good one. Colin’s legs held up, Deborah."
    assert put_right_names(text, his_name="Walter", given=()) == (
        "Walter, a good one. Walter’s legs held up, Walter.",
        ["Deborah", "Colin", "Deborah"],
    )


@pytest.mark.parametrize(
    "given",
    [
        ("Rode with Deborah.",),
        ("rode with deborah",),
        ("Nothing here.", '{"notes": "Legs fine.\\nDeborah came too."}'),
        ('{"notes": "Deborah\\u2019s idea"}',),
        ('{"title": "Deborah\'s Short Mix"}',),
    ],
)
def test_a_name_it_was_given_is_left_alone(given: tuple[str, ...]) -> None:
    text = "Riding with Deborah suited you."
    assert put_right_names(text, his_name="Walter", given=given) == (text, [])


@pytest.mark.parametrize(
    "text",
    [
        "Nice work, Walter.",
        "Hold it the way Helen Smith would.",
        "The loop by James Street is flat.",
        "Rest up for St Andrew's Day.",
        "Rest up for St. Andrew's Day.",
        "Storm Deborah kept you indoors.",
        "Mary Anne came too.",
        "A steady Eddie of a ride.",
        "That is robbing Peter to pay Paul.",
        "Annual, Daniels and mid-Deborah are not names here.",
        "deborah in lower case is not a name here.",
        "",
    ],
)
def test_what_is_not_him_being_called_something_else_is_left_alone(text: str) -> None:
    assert put_right_names(text, his_name="Walter", given=()) == (text, [])


def test_only_his_first_name_goes_in_and_no_name_changes_nothing() -> None:
    text = "Nice work, Deborah."
    assert _right(text, his_name="Walter Example") == "Nice work, Walter."
    for missing in ("", "  "):
        assert _right(text, his_name=missing) == text
    # However his profile spells it, his own name is never the wrong one.
    assert _right("Nice work, Walter.", his_name="walter") == "Nice work, Walter."


@pytest.mark.parametrize(
    "word",
    # Words a read uses, or might: listing one would put his name in the middle of a sentence.
    "Amber April May June Max Mark Will Grace Rose Jack Frank Miles Joy Arnold Bruce Scott Thomas "
    "Alexander Douglas Allen Olive Ginger Jasmine Basil Victoria Stella Angus Ben Glen Iona Isla "
    "Lewis Arran Craig".split(),
)
def test_a_name_that_is_also_a_word_is_never_listed(word: str) -> None:
    assert word not in FIRST_NAMES


def test_no_listed_name_is_in_what_the_coach_is_told() -> None:
    told = [param.values[0].system_prompt for param in READS]
    told += [morning_analysis.SYSTEM_PROMPT, reviews.SYSTEM_PROMPT]
    told.append(build_morning_user_prompt(_stored().context_packet))
    for text in told:
        assert put_right_names(text, his_name="Walter", given=()) == (text, []), text[:80]

"""Batch 407.8 and 407.9: a symptom he has reported is carried, and never asked for again.

* 407.8: the weekly review's packet carries a symptom that still held on his latest morning,
  and the review is told the week ahead waits on it (the 13 Dec review never had it);
* 407.9: the breathing-rate notice keeps its figures but asks for no report the morning
  already holds (11 Dec: it asked him to say if a cold was coming on a day he had reported
  a fever).

Every figure and date here is invented.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from src.models.coaching import Analysis
from src.services import reviews
from src.services.morning_verdict import (
    RESPIRATION_ALREADY_REPORTED,
    RESPIRATION_COLD_ASK,
    acute_physiology_rail,
)
from src.services.reviews import (
    HOLD_FLOOR,
    HOLD_FOLLOW_UP,
    REVIEW_SYMPTOM_HOLD_RULE,
    ReviewService,
    symptom_hold,
)
from src.services.symptom_check import (
    EASING_BLOOD_PRESSURE,
    EASING_FEVER_FOLLOW_UP,
    EASING_FEVER_RETURN,
    FOLLOW_UP_CLEARED,
    SYMPTOM_FLOORS,
    SYMPTOMS_FEVER_ACHES,
    ChestFollowUp,
    FeverFollowUp,
    plain_floor_reason,
)
from tests.test_batch_302_stored_morning import _savepoint_session
from tests.test_batch_303_medical_follow_through import SEEDED_THURSDAY, _seed_good_days
from tests.test_morning_verdict import _baselines, _metric, _sleep

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-16-batch-407-wording.md"

TODAY = date(2026, 9, 2)  # test_morning_verdict's morning
HISTORY = [46, 47, 48, 52, 42] * 6  # as Batch 339's test: HRV 42 is off against these


# -- 407.9: the breathing-rate notice -----------------------------------------------------------


def _breathing(**symptoms: Any) -> dict[str, Any]:
    acute = acute_physiology_rail(
        daily_metric=_metric(last_night_hrv=42),
        sleep=_sleep(respiration=14),
        baselines=_baselines(),
        recent_daily_metrics=[
            _metric(day=TODAY - timedelta(days=offset + 1), last_night_hrv=value)
            for offset, value in enumerate(HISTORY)
        ],
        recent_sleeps=[_sleep(day=TODAY - timedelta(days=1), respiration=14)],
        **symptoms,
    )
    signal: dict[str, Any] = acute["respiration"]
    return signal


def test_the_notice_asks_about_a_cold_only_when_nothing_is_reported() -> None:
    plain = _breathing()
    assert plain["triggered"] is True and plain["symptomsReported"] is False
    assert plain["escalation"].endswith(RESPIRATION_COLD_ASK)


def test_a_morning_that_holds_his_report_asks_for_nothing() -> None:
    reported_on = TODAY - timedelta(days=2)
    for symptoms in (
        {"symptom_answer": SYMPTOMS_FEVER_ACHES},
        {"fever_follow_up": FeverFollowUp(reported_on=reported_on)},
        {"chest_follow_up": ChestFollowUp(reported_on=reported_on)},
        {"symptom_easing": {"kind": EASING_FEVER_RETURN, "day": 1, "of": 2}},
        {"symptom_easing": {"kind": EASING_FEVER_FOLLOW_UP}},
    ):
        signal = _breathing(**symptoms)
        assert signal["triggered"] is True, symptoms
        assert signal["symptomsReported"] is True, symptoms
        message = signal["escalation"]
        # The figures stay; the ask goes.
        assert message.startswith("Your breathing rate has been up for two nights ("), symptoms
        assert message.endswith(RESPIRATION_ALREADY_REPORTED), symptoms
        assert "tell me in your check-in" not in message, symptoms


def test_a_closed_follow_up_or_a_reading_is_not_a_report() -> None:
    reported_on = TODAY - timedelta(days=2)
    for symptoms in (
        {"fever_follow_up": FeverFollowUp(reported_on=reported_on, answer=FOLLOW_UP_CLEARED)},
        {"symptom_easing": {"kind": EASING_BLOOD_PRESSURE}},
    ):
        assert _breathing(**symptoms)["symptomsReported"] is False, symptoms


# -- 407.8: the weekly review and a symptom that still holds -----------------------------------

SUNDAY = date(2026, 3, 15)
MONDAY = SUNDAY + timedelta(days=1)

FLOOR = {
    "triggered": True,
    "answer": SYMPTOMS_FEVER_ACHES,
    "label": "Fever, aches or a chest infection",
    "floor": "no_training_until_clear",
    "reason": SYMPTOM_FLOORS[SYMPTOMS_FEVER_ACHES].reason,
    "planLine": "No training today.",
    "easing": None,
    "feverFollowUp": {"reportedOn": "2026-03-13", "answer": None, "open": True},
    "chestFollowUp": None,
}


def test_a_floor_on_his_latest_morning_holds_the_week_and_says_no_colour() -> None:
    hold = symptom_hold(FLOOR, morning=SUNDAY, week_start=MONDAY)

    assert hold is not None
    assert hold["kind"] == HOLD_FLOOR
    assert hold["openFollowUps"] == ["fever"]
    # The floor's own reason, without its colour.
    assert hold["reason"] == plain_floor_reason(FLOOR["reason"])
    assert "Red" not in hold["reason"] and "Red" in FLOOR["reason"]
    assert hold["planLine"] == "No training today."


def test_an_open_follow_up_with_no_floor_holds_the_week() -> None:
    easing = {
        "kind": EASING_FEVER_FOLLOW_UP,
        "reason": "Riding stays easy until the fever has gone for a full day.",
        "planLine": "Easy riding only.",
        "reportedOn": "2026-03-13",
    }
    held = symptom_hold(
        {**FLOOR, "triggered": False, "easing": easing}, morning=SUNDAY, week_start=MONDAY
    )
    assert held is not None and held["kind"] == EASING_FEVER_FOLLOW_UP
    assert held["reason"] == easing["reason"]
    # A follow-up still open with no easing recorded holds too.
    bare = symptom_hold({**FLOOR, "triggered": False}, morning=SUNDAY, week_start=MONDAY)
    assert bare is not None and bare["kind"] == HOLD_FOLLOW_UP


def test_the_easy_days_back_hold_only_the_days_they_still_cover() -> None:
    def back(day: int) -> dict[str, Any] | None:
        easing = {"kind": EASING_FEVER_RETURN, "day": day, "of": 2, "reason": "Easy day back."}
        symptoms = {**FLOOR, "triggered": False, "easing": easing, "feverFollowUp": None}
        return symptom_hold(symptoms, morning=SUNDAY, week_start=MONDAY)

    first = back(1)
    assert first is not None
    assert (first["easyUntil"], first["easyUntilDay"]) == ("2026-03-16", "Monday 16 Mar")
    # Sunday was the last easy day: nothing holds the week ahead.
    assert back(2) is None


def test_nothing_reported_or_a_reading_alone_holds_nothing() -> None:
    clear = {**FLOOR, "triggered": False, "feverFollowUp": None}
    assert symptom_hold(clear, morning=SUNDAY, week_start=MONDAY) is None
    pressure = {**clear, "easing": {"kind": EASING_BLOOD_PRESSURE, "reason": "Very high."}}
    assert symptom_hold(pressure, morning=SUNDAY, week_start=MONDAY) is None
    assert symptom_hold(None, morning=SUNDAY, week_start=MONDAY) is None


def test_the_review_is_told_the_week_waits_and_the_version_moved() -> None:
    prompt = " ".join(reviews.SYSTEM_PROMPT.split())
    rule = " ".join(REVIEW_SYMPTOM_HOLD_RULE.split())

    assert rule in prompt
    assert "every session planned for the week ahead waits on it" in rule
    assert "Never say when it will clear, and never decide for him whether it has." in rule
    assert reviews.PROMPT_VERSION == "reviews-v17-2026-12-16"


def test_the_new_words_are_in_the_draft() -> None:
    draft = " ".join(DRAFT.read_text(encoding="utf-8").split()).replace("’", "'")

    assert RESPIRATION_ALREADY_REPORTED in draft
    assert " ".join(REVIEW_SYMPTOM_HOLD_RULE.split()) in draft


# -- on Postgres -------------------------------------------------------------------------------


async def _store_morning(
    session: Any, user_id: uuid.UUID, day: date, hour: int, symptoms: dict[str, Any] | None
) -> None:
    session.add(
        Analysis(
            user_id=user_id,
            analysis_type="morning",
            subject_date=day,
            generated_at_utc=datetime.combine(day, datetime.min.time()) + timedelta(hours=hour),
            prompt_version="test",
            verdict="Amber",
            context_packet={"verdict": {"acutePhysiology": {"symptoms": symptoms}}},
            output_markdown="",
            raw_response={},
        )
    )
    await session.commit()


@pytest.mark.asyncio
async def test_on_postgres_the_review_reads_his_latest_morning(db_conn: AsyncConnection) -> None:
    first = SEEDED_THURSDAY
    async with _savepoint_session(db_conn) as session:
        player, _entries, _rides = await _seed_good_days(session, first, 3)
        service = ReviewService(session)
        await _store_morning(session, player.id, first, 7, None)
        await _store_morning(session, player.id, first + timedelta(days=1), 7, None)
        # A later check-in that morning set the floor: the freshest run wins.
        await _store_morning(session, player.id, first + timedelta(days=1), 9, FLOOR)

        latest = await service._latest_symptoms(player.id, first, first + timedelta(days=6))
        assert latest is not None
        assert latest[0] == first + timedelta(days=1)
        assert latest[1]["floor"] == "no_training_until_clear"
        # A window with no morning in it reads nothing.
        before = first - timedelta(days=7)
        assert await service._latest_symptoms(player.id, before, first - timedelta(1)) is None

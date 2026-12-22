"""Batch 396: the words behind a vague brief, and no health figure in a reviewer's summary.

Two of the daily reviewer's first eight one-line summaries carried health figures, which its
instructions forbid and Craig's Sunday digest would have emailed. The app refuses one now,
and the digest leaves out any that is already stored. Every figure here is invented.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src.config import settings
from src.database import get_db
from src.main import app
from src.services import improvement_items, morning_analysis, weekly_digest
from src.services.daily_review import ItemIn
from src.services.improvement_items import figures_in
from src.services.morning_verdict import WIND_DOWN_DETAIL, _breathwork_recommendation
from src.services.tonight_advice import (
    ADVICE_HRV,
    ADVICE_SLEEP,
    ADVICE_WORDS,
    REASON_HRV_AND_RESTING_HR,
    REASON_HRV_NIGHT,
    REASON_HRV_WEEK,
    REASON_RESTING_HR,
    tonight_advice,
)
from tests.test_batch_390_improvement_queue import READ, WRITE
from tests.test_batch_391_weekly_digest import _healthy

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-01-batch-396-wording.md"
LOOP = REPO / "docs" / "agent-commands" / "loop-review.md"


# -- tonight's reason names the reading --------------------------------------------------------


def _heart(*signals: tuple[str, str], rating: str = "mild") -> dict[str, Any]:
    return {
        "graded": {
            "domains": [
                {
                    "domain": "autonomic",
                    "rating": rating,
                    "signals": [{"signal": name, "rating": rated} for name, rated in signals],
                }
            ]
        }
    }


@pytest.mark.parametrize(
    ("signals", "reason"),
    [
        ([("hrv_7_day", "mild")], REASON_HRV_WEEK),
        ([("hrv_7_day_persistent", "marked")], REASON_HRV_WEEK),
        ([("hrv_7_day_catching_up", "mild")], REASON_HRV_WEEK),
        ([("hrv_7_day_low_night", "marked")], REASON_HRV_WEEK),
        ([("hrv_overnight", "mild")], REASON_HRV_NIGHT),
        ([("hrv_overnight", "mild"), ("hrv_7_day", "mild")], REASON_HRV_WEEK),
        ([("resting_hr", "marked")], REASON_RESTING_HR),
        ([("resting_hr_two_mornings", "mild")], REASON_RESTING_HR),
        ([("hrv_7_day", "mild"), ("resting_hr", "mild")], REASON_HRV_AND_RESTING_HR),
        ([("hrv_overnight", "mild"), ("resting_hr", "mild")], REASON_HRV_AND_RESTING_HR),
        # A reading that was not off is not the reason.
        ([("hrv_7_day", "mild"), ("resting_hr", "none")], REASON_HRV_WEEK),
    ],
)
def test_the_reason_is_the_reading_that_was_off(
    signals: list[tuple[str, str]], reason: str
) -> None:
    advice = tonight_advice(_heart(*signals))
    assert advice is not None and advice.key == ADVICE_HRV
    assert advice.reason == reason
    # The advice itself is the one Craig signed off.
    assert advice.line == ADVICE_WORDS[ADVICE_HRV]["line"]
    assert advice.evidence == ADVICE_WORDS[ADVICE_HRV]["evidence"]


def test_a_morning_that_named_no_reading_keeps_the_general_reason() -> None:
    advice = tonight_advice(_heart())
    assert advice is not None and advice.reason == ADVICE_WORDS[ADVICE_HRV]["reason"]


def test_the_other_reasons_are_unchanged() -> None:
    advice = tonight_advice(
        {"graded": {"domains": [{"domain": "sleep", "rating": "mild", "signals": []}]}}
    )
    assert advice is not None and advice.reason == ADVICE_WORDS[ADVICE_SLEEP]["reason"]


def test_the_wind_down_lines_no_longer_name_a_recovery_signal() -> None:
    line = _breathwork_recommendation(None, None)
    assert line == "Add a short breathwork session today to help you wind down."
    [action] = [
        item
        for item in morning_analysis.build_today_actions(
            verdict={}, planned_workouts=[], thermal_review={}, recommend_breathwork=True
        )
        if item["kind"] == "sleep"
    ]
    assert action["detail"] == WIND_DOWN_DETAIL
    for text in (line, WIND_DOWN_DETAIL):
        assert "recovery signal" not in text and "down-regulate" not in text


# -- a summary carries no health figure --------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Morning brief gives the 7-day HRV usual two ways, in the prose and in the list",
        "Brief of 29 Nov blames the wrong reading; the stored reason is the holiday",
        "Two reads, 29–30 Nov 2026, name the wrong field",
        "Post-walk read of 2026-11-30 calls recordedMin the moving time",
        "hrv_7_day_persistent is not named; acutePhysiology.overnightHrv.usualMs is",
        "A Zone 2 ride (Z2) was read as VO2 work; SpO2 and VO2max are fine",
        "Repeat of item 5bd38ea4 under morning v71, Batch 389 and Decision #506",
        "The 84-night and 4-week windows were mixed up",
        "Feed answered HTTP 422 once",
        "Three mornings running, the call has no reason",
    ],
)
def test_dates_and_names_are_not_figures(text: str) -> None:
    assert figures_in(text) == []


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("HRV usual given two ways (61 in prose, 60 in the list)", ["61", "60"]),
        ("Body Battery usual (71) and gap (4) do not match", ["71", "4"]),
        ("HRV said 51ms, not 58 ms", ["51", "58"]),
        ("Sleep score 64 against 75", ["64", "75"]),
        ("REM 15.0% is below 16.2–21.4%", ["15.0", "16.2", "21.4"]),
        ("In bed from 22:05", ["22:05"]),
        ("Blood pressure 141/92", ["141/92"]),
        ("Walked 3,100 m in 64 minutes", ["3,100", "64"]),
        ("Weight up to 90.5kg", ["90.5"]),
    ],
)
def test_a_health_figure_is_found(text: str, found: list[str]) -> None:
    assert figures_in(text) == found


def _item(**over: Any) -> dict[str, Any]:
    return {
        "source": "review",
        "kind": "figure_mismatch",
        "topic": "baseline",
        "eventType": "item",
        "eventId": "1a2b3c4d-0000-4000-8000-00000000abcd",
        "words": {"loop": "The brief said 71; the packet holds 70."},
        **over,
    }


def test_an_item_with_figures_in_its_words_only_is_accepted() -> None:
    assert ItemIn(**_item()).words.loop.startswith("The brief said")


@pytest.mark.parametrize(
    ("over", "where"),
    [
        ({"summary": "Body Battery usual (71) does not match"}, "summary"),
        ({"detail": {"figure": "HRV 61"}}, "detail.figure"),
        ({"detail": {"figure": 61}}, "detail.figure"),
        ({"detail": {"reason": "60.5 against 61"}}, "detail.reason"),
        ({"kind": "usual_61 wrong by 4"}, "kind"),
    ],
)
def test_a_figure_anywhere_else_is_refused_and_told_where_it_belongs(
    over: dict[str, Any], where: str
) -> None:
    with pytest.raises(ValidationError) as refused:
        ItemIn(**_item(**over))
    message = str(refused.value)
    assert where.split(".")[0] in message


def test_unrecognised_detail_is_refused_before_storage() -> None:
    with pytest.raises(ValidationError):
        ItemIn(**_item(detail={"hrv_ms": 61, "subject_date": "2026-11-29", "rating": "spot_on"}))


@pytest.mark.asyncio
async def test_the_route_refuses_it_and_files_nothing(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ops_feed_read_token", READ)
    monkeypatch.setattr(settings, "ops_feed_write_token", WRITE)
    factory = async_sessionmaker(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )

    async def db_override() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db_override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            write = {"Authorization": f"Bearer {WRITE}"}
            read = {"Authorization": f"Bearer {READ}"}
            bad = _item(summary="HRV usual 61 in prose, 60 in the list")
            refused = await http.post("/api/v1/ops/items", headers=write, json=bad)
            assert refused.status_code == 422 and "words" in refused.text
            # Without the token it is still just unauthorised.
            assert (await http.post("/api/v1/ops/items", json=bad)).status_code == 401
            listed = await http.get("/api/v1/ops/items?state=all", headers=read)
            assert listed.json()["data"]["items"] == []
            assert "61" not in refused.text
            async with factory() as session:
                event_id = await improvement_items.record(
                    session,
                    source="alert",
                    kind="backup",
                    summary="Backup",
                    fingerprint="synthetic-alert",
                )
                await session.commit()
            accepted = await http.post(
                "/api/v1/ops/items", headers=write, json=_item(eventId=str(event_id))
            )
            assert accepted.status_code == 201
            assert "The brief said" not in accepted.text
    finally:
        app.dependency_overrides.pop(get_db, None)


# -- the digest --------------------------------------------------------------------------------


def test_the_digest_never_emails_a_stored_summary_that_carries_a_figure() -> None:
    data = _healthy()
    data.findings = [
        {
            "summary": "HRV usual two ways (61 in prose, 60 in the list)",
            "kind": "surface_disagreement",
            "detail": {"subject_date": "2026-11-29", "analysis_type": "post_walk"},
            "lane": "fix_alone",
            "state": "triaged",
        },
        {
            "summary": "Usual 71 is not the packet's",
            "kind": "figure_mismatch",
            "detail": {},
            "lane": "fix_alone",
            "state": "triaged",
        },
        {
            "summary": "A post-ride read used a field name",
            "kind": "app_words",
            "detail": {},
            "lane": "fix_alone",
            "state": "triaged",
        },
    ]
    _subject, body = weekly_digest.compose(data)
    assert "61" not in body and "71" not in body
    assert "Conflicting displays" in body and "Figure mismatch" in body
    assert "Internal wording" in body
    assert "A post-ride read used a field name" not in body


# -- the reviewer's instructions ---------------------------------------------------------------


def test_the_instructions_say_what_the_app_refuses_and_how_to_list_items() -> None:
    text = " ".join(LOOP.read_text(encoding="utf-8").split())
    assert "refuses an item (422) with a free-text summary" in text
    assert "`GET /items?state=open&limit=300`" in text
    assert "No notifications to anyone" in text


def test_examples_use_only_the_permitted_fields() -> None:
    import json

    from src.services.daily_review import Report, Triage

    examples = re.findall(r"```json\s+(.*?)\s+```", LOOP.read_text(), re.DOTALL)
    finding, patch, report = [json.loads(example) for example in examples]
    finding["eventId"] = "11111111-1111-4111-8111-111111111111"
    assert ItemIn.model_validate(finding).topic == "time"
    assert Triage.model_validate(patch["proposal"]).action == "correct"
    assert Report.model_validate(report).blocked == 0


def test_the_instructions_check_what_the_first_two_runs_missed() -> None:
    text = " ".join(LOOP.read_text(encoding="utf-8").split())
    for words in (
        "every clock time is the session's own local one",
        'every "inside", "above" or "below" your usual range is true of the figures beside it',
        "a sleep stage is set against his own usual range and nothing else",
    ):
        assert words in text, words


# -- the words Craig signs off -----------------------------------------------------------------


def test_every_new_line_is_in_the_draft() -> None:
    draft = " ".join(re.sub(r"\n>", " ", DRAFT.read_text(encoding="utf-8")).split())
    for words in (
        REASON_HRV_WEEK,
        REASON_HRV_NIGHT,
        REASON_RESTING_HR,
        REASON_HRV_AND_RESTING_HR,
        WIND_DOWN_DETAIL,
        "Add a short breathwork session today to help you wind down.",
    ):
        assert words in draft, words

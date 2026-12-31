"""Batch 423: everything he types in a check-in is read, and a lever is named only for what it
was measured against.

* A check-in has two boxes, a few words on how he feels and his notes. The reader was given
  the notes alone, so a symptom typed in the other box did nothing.
* No driver is measured against his resting heart rate. The card had fallen back to the
  drivers of his sleep score and said one of them tracked his heart rate.

Every check-in, figure and day here is invented.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, async_sessionmaker

from src.models.coaching import CheckInReading, ManualEntry
from src.services.away_nights import current_readings, recorded_away_wake_dates
from src.services.driver_levers import select_lever, select_levers
from src.services.insights import OUTCOME_RECOVERY_HRV, OUTCOME_REM_SLEEP_MIN, OUTCOME_SLEEP_SCORE
from src.services.notes_reader import (
    STATUS_FAILED,
    STATUS_NO_NOTES,
    STATUS_READ,
    NotesReaderService,
    day_effects,
    notes_hash,
)
from src.services.recorded_disruptions import load_recorded_disruptions
from tests.test_batch_297_notes_reader import FakeNotesClient, _flag, _reading, _seed
from tests.test_driver_levers import _correlations

MORNING = datetime(2032, 6, 8, 7, 30)
FEEL = "Bit wobbly on the stairs."
NOTES = "Slept with the window open."


class _Listening(FakeNotesClient):
    """The reader's model, keeping what it was sent."""

    def __init__(self, reading: dict[str, Any] | None = None, error: bool = False) -> None:
        super().__init__(reading, error)
        self.heard: list[str] = []

    async def read(self, notes: str) -> dict[str, Any]:
        self.heard.append(notes)
        return await super().read(notes)


def _entry(feel: str | None, notes: str | None, at: datetime = MORNING) -> ManualEntry:
    return ManualEntry(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        entry_date=at.date(),
        entry_at_utc=at,
        feel=feel,
        notes=notes,
    )


def _stored(entry: ManualEntry, text: str, reading: dict[str, Any], status: str = "read") -> Any:
    return Mock(
        manual_entry_id=entry.id,
        notes_sha256=notes_hash(text),
        status=status,
        reading=reading,
        created_at=MORNING,
        updated_at=MORNING,
        model_name="claude-test",
        prompt_version="notes-reader-test",
    )


# -- what the reader is given --------------------------------------------------------------


@pytest.mark.parametrize(
    ("feel", "notes", "heard"),
    [
        (FEEL, NOTES, [f"{FEEL}\n{NOTES}"]),
        (FEEL, None, [FEEL]),
        (f"  {FEEL} ", "   ", [FEEL]),
        (None, NOTES, [NOTES]),
        ("", "", []),
    ],
)
@pytest.mark.asyncio
async def test_both_boxes_are_read_in_one_call(
    db_conn: AsyncConnection, feel: str | None, notes: str | None, heard: list[str]
) -> None:
    async with async_sessionmaker(bind=db_conn, expire_on_commit=False)() as session:
        player, entry = await _seed(session, "")
        entry.feel, entry.notes = feel, notes
        await session.commit()
        client = _Listening()
        service = NotesReaderService(session)
        for _ in range(2):  # a second brief that morning reads nothing again
            await service.ensure_reading(player.id, [entry], client=client)
        assert client.heard == heard


@pytest.mark.asyncio
async def test_a_changed_word_in_either_box_is_read_again(db_conn: AsyncConnection) -> None:
    async with async_sessionmaker(bind=db_conn, expire_on_commit=False)() as session:
        player, entry = await _seed(session, NOTES)
        entry.feel = "Feel fine."
        service, client = NotesReaderService(session), _Listening()
        await service.ensure_reading(player.id, [entry], client=client)
        entry.feel = FEEL
        await service.ensure_reading(player.id, [entry], client=client)
        assert client.heard == [f"Feel fine.\n{NOTES}", f"{FEEL}\n{NOTES}"]


# -- what it does to the morning -----------------------------------------------------------


def test_a_symptom_typed_only_in_the_few_words_counts() -> None:
    entry = _entry(FEEL, None)
    reading = _reading(chest_heart=_flag("present", words="wobbly"))
    effects = day_effects([entry], [_stored(entry, FEEL, reading)])
    assert (effects.status, effects.symptom_answer) == (STATUS_READ, "chest_heart")
    # Nothing typed is still no note.
    assert day_effects([_entry(None, " ")], []).status == STATUS_NO_NOTES


def test_a_racing_heart_in_the_few_words_asks_him() -> None:
    entry = _entry("HR shot up on the stairs.", None)
    effects = day_effects([entry], [_stored(entry, "HR shot up on the stairs.", _reading())])
    assert effects.chest_question is True


def test_a_later_check_in_with_only_a_few_words_never_hides_an_earlier_note() -> None:
    note = _entry(None, "Sore throat.")
    later = _entry("Feel fine.", None, MORNING + timedelta(hours=2))
    readings = [
        _stored(note, "Sore throat.", _reading(head_cold=_flag("present"))),
        _stored(later, "Feel fine.", _reading()),
    ]
    assert day_effects([later, note], readings).symptom_answer == "head_cold"


# -- readings made before both boxes were read ----------------------------------------------


def test_an_earlier_reading_of_the_notes_alone_still_speaks_for_them() -> None:
    entry = _entry(FEEL, NOTES)
    old = _stored(entry, NOTES, _reading(head_cold=_flag("present")))
    assert day_effects([entry], [old]).symptom_answer == "head_cold"
    assert current_readings([entry], [old]) == {entry.id: old.reading}
    # The reading of both boxes takes its place, but a failed one does not.
    both = _stored(entry, f"{FEEL}\n{NOTES}", _reading(fever_aches=_flag("present")))
    assert day_effects([entry], [old, both]).symptom_answer == "fever_aches"
    assert current_readings([entry], [old, both]) == {entry.id: both.reading}
    failed = _stored(entry, f"{FEEL}\n{NOTES}", {}, STATUS_FAILED)
    assert day_effects([entry], [failed, old]).symptom_answer == "head_cold"


@pytest.mark.parametrize("read_from", [NOTES, f"{FEEL}\n{NOTES}"])
@pytest.mark.asyncio
async def test_a_drink_and_a_night_away_stay_on_record(
    db_conn: AsyncConnection, read_from: str
) -> None:
    async with async_sessionmaker(bind=db_conn, expire_on_commit=False)() as session:
        player, entry = await _seed(session, NOTES)
        entry.feel = FEEL
        said = {"state": "present", "when": "last_night", "words": "window open"}
        session.add(
            CheckInReading(
                user_id=player.id,
                manual_entry_id=entry.id,
                notes_sha256=notes_hash(read_from),
                status="read",
                reading=_reading(alcohol=said, travel=said),
                prompt_version="notes-reader-test",
            )
        )
        await session.commit()
        day: date = entry.entry_date
        record = await load_recorded_disruptions(
            session, player.id, windows=[], window_start=day, as_of=day
        )
        assert {item["reason"] for item in record.to_packet()["items"]} == {"alcohol", "travel"}
        away = await recorded_away_wake_dates(session, player.id, start=day, end=day)
        assert away == {day}
        assert await session.scalar(select(ManualEntry.feel).where(ManualEntry.id == entry.id))


# -- the resting heart rate's lever ----------------------------------------------------------


def test_no_lever_is_named_for_a_heart_rate_nothing_is_measured_against() -> None:
    rows = [("bedroom_critical_minutes", -0.45, 120), ("prev_day_stress_avg", -0.5, 120)]
    outcomes = {
        name: _correlations(rows, name)
        for name in (OUTCOME_SLEEP_SCORE, OUTCOME_RECOVERY_HRV, OUTCOME_REM_SLEEP_MIN)
    }
    assert select_lever("resting_heart_rate_bpm", outcomes) is None
    assert select_levers("resting_heart_rate_bpm", outcomes) == []
    # A flag whose own outcome is measured keeps its lever.
    for metric in ("sleep_score", "hrv_7_day_avg_ms", "rem_sleep_pct"):
        assert select_lever(metric, outcomes) is not None

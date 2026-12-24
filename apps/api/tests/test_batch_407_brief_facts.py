"""Batch 407.6, 407.7 and the items folded in on 16 Dec: the brief's facts said one way.

* 407.7: his usual HRV is one figure, rounded as the metrics list rounds it, and the list
  names his recovery week's usual only when the call does;
* 407.6: his check-in word is quoted as he chose it;
* a reading outside his usual range is never said to be inside it;
* the morning's suggested move is named in the call;
* a day is named by the weekday the packet gives it, and day 1 of 2 is today.

Every figure and date here is invented.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from src.services.brief_app_sections import metrics_lines
from src.services.brief_check import (
    MISS_CHECKIN_WORD,
    MISS_RANGE_CLAIM,
    MISS_SWAP_UNNAMED,
    check_brief,
)
from src.services.hrv_usual import correct_usual_hrv, recovery_week_usual, usual_hrv
from src.services.morning_analysis import SYSTEM_PROMPT
from src.services.plain_words_repair import OUTCOME_REPAIRED, finish_brief
from src.services.recorded_disruptions import RecordedDisruption, day_words

HRV_ROW = {
    "metricKey": "hrv_7_day_avg_ms",
    "label": "7-day average HRV",
    "currentValue": 51,
    "baselineMean": 55.5,
    "baselineMedian": None,
    "lowerQuartile": 53,
    "upperQuartile": 58,
}
RHR_ROW = {
    "metricKey": "resting_heart_rate_bpm",
    "label": "Resting heart rate",
    "currentValue": 52,
    "baselineMedian": 50,
    "lowerQuartile": 49,
    "upperQuartile": 51,
}
SLEEP_ROW = {
    "metricKey": "sleep_score",
    "label": "Sleep score",
    "currentValue": 80,
    "baselineMedian": 78,
    "lowerQuartile": 74,
    "upperQuartile": 82,
}


def _morning(**extra: Any) -> dict[str, Any]:
    packet: dict[str, Any] = {
        "todaysCall": {"key": "as_planned", "headline": "As planned", "readingWords": "Ready"},
        "verdict": {
            "subjectiveLabel": "Meh",
            "acutePhysiology": {"overnightHrv": {"usualMs": 55.5, "currentMs": 60}},
            "graded": {"domains": []},
        },
        "metricsVsBaselines": [HRV_ROW, RHR_ROW, SLEEP_ROW],
    }
    packet.update(extra)
    return packet


def _recovery_week(packet: dict[str, Any]) -> dict[str, Any]:
    packet["verdict"]["graded"]["domains"] = [
        {
            "domain": "autonomic",
            "signals": [{"reference": "his recovery-week usual 57.4 ms, SD 4.1 ms"}],
        }
    ]
    return packet


def _brief(call: str, rest: str = "You slept well.") -> str:
    return f"## Today's call\n\nAs planned · Ready\n\n{call}\n\n## Sleep and recovery\n\n{rest}\n"


# -- 407.7: his usual HRV --------------------------------------------------------------------


def test_his_usual_is_rounded_as_the_list_rounds_it() -> None:
    packet = _morning()
    assert usual_hrv(packet) == 56

    text, corrections = correct_usual_hrv(
        packet, _brief("Your 7-day HRV is 51 against your usual 55.")
    )

    assert "51 against your usual 56." in text
    assert corrections == [{"said": "55", "corrected": "56", "kind": "usual"}]


def test_last_nights_reading_is_never_given_as_his_usual() -> None:
    call = "Your HRV sat at 60 against your usual 60, resting heart rate 52 against your usual 50."
    text, corrections = correct_usual_hrv(_morning(), _brief(call))

    assert "60 against your usual 56, resting heart rate 52 against your usual 50." in text
    assert [item["said"] for item in corrections] == ["60"]


def test_a_recovery_weeks_usual_is_kept_only_when_said_as_one() -> None:
    packet = _recovery_week(_morning())
    assert recovery_week_usual(packet) == 57

    said_plainly = _brief("Your 7-day HRV is 51 ms, under your usual 57.")
    text, _ = correct_usual_hrv(packet, said_plainly)
    assert "under your usual 56." in text

    said_as_one = _brief("Your 7-day HRV is 51 ms against 58, your usual for a recovery week.")
    text, corrections = correct_usual_hrv(packet, said_as_one)
    assert "against 57, your usual for a recovery week" in text
    assert corrections == [{"said": "58", "corrected": "57", "kind": "recoveryWeek"}]

    right = _brief("Your 7-day HRV is 51 ms against 57, your usual for a recovery week.")
    assert correct_usual_hrv(packet, right) == (right, [])


def test_the_metrics_list_and_other_measures_are_left_alone() -> None:
    brief = (
        _brief("Your resting heart rate is 52 against your usual 50.")
        + "\n## Metrics vs baselines\n- **7-day average HRV:** your usual 99 ms here.\n"
    )
    assert correct_usual_hrv(_morning(), brief) == (brief, [])
    # No usual stored: nothing to correct against.
    bare = _morning()
    bare["verdict"]["acutePhysiology"] = {}
    text = _brief("Your HRV is 51 against your usual 55.")
    assert correct_usual_hrv(bare, text) == (text, [])


def test_the_lists_recovery_week_line_only_when_the_call_gives_that_usual() -> None:
    packet = _recovery_week(_morning())

    def hrv(call: str) -> str:
        return next(line for line in metrics_lines(packet, call) if "HRV" in line)

    assert "recovery week" not in hrv("Your HRV is under your usual 56.")
    named = hrv("Your HRV is 51 ms against 57, your usual for a recovery week.")
    assert "Today's call sets it against 57 ms, your usual for a recovery week." in named


async def test_finishing_the_brief_corrects_and_records_it() -> None:
    packet = _morning()
    finished, record = await finish_brief(
        packet, _brief("Your 7-day HRV is 51 against your usual 55."), call=None
    )

    assert "against your usual 56" in finished
    assert record == {
        "attempted": False,
        "hrvUsualCorrected": [{"said": "55", "corrected": "56", "kind": "usual"}],
    }


# -- 407.6: his check-in word -----------------------------------------------------------------


async def test_his_check_in_word_is_quoted_as_he_chose_it() -> None:
    packet = _morning()
    for said in ('You said you felt well below "Meh".', 'You felt about "Meh" today.'):
        check = check_brief(packet, _brief(said))
        assert MISS_CHECKIN_WORD in check.misses, said
    plain = check_brief(packet, _brief('You said you felt "Meh", and your note adds a cold.'))
    assert MISS_CHECKIN_WORD not in plain.misses
    # A word that is not his today is not looked for.
    assert MISS_CHECKIN_WORD not in check_brief(packet, _brief("Well below Good.")).misses

    seen: list[str] = []

    async def call(system: str, user: str) -> str:
        seen.append(user)
        return _brief('You said you felt "Meh".')

    text, record = await finish_brief(
        packet, _brief('You said you felt well below "Meh".'), call=call
    )

    assert record["outcome"] == OUTCOME_REPAIRED
    assert (
        'never with a word before it that changes it (the brief says "well below "Meh")'
        in (seen[0])
    )
    assert "well below" not in text


# -- folded in: a range claim, the suggested move, the weekday ---------------------------------


def test_a_reading_just_above_its_range_is_never_said_to_be_inside_it() -> None:
    claim = (
        "Overnight HRV averaged 60 ms and resting heart rate was 52 bpm — both comfortably "
        "within what your recent nights look like."
    )
    check = check_brief(_morning(), _brief("Fine.", claim))

    assert MISS_RANGE_CLAIM in check.misses
    assert check.range_claims == ((claim, "resting heart rate", "just above"),)
    # A sentence that puts each reading where it is passes.
    fair = "Your sleep score was 80, while your resting heart rate sat just above your usual range."
    assert MISS_RANGE_CLAIM not in check_brief(_morning(), _brief("Fine.", fair)).misses
    inside = "Your sleep score is inside your usual range."
    assert MISS_RANGE_CLAIM not in check_brief(_morning(), _brief("Fine.", inside)).misses


async def test_the_morning_suggested_move_is_named_in_the_call() -> None:
    swap = {
        "hardWorkoutId": "w1",
        "hardTitle": "VO2 4x4",
        "hardWeekday": "Tuesday",
        "moveToWeekday": "Saturday",
        "moveToDate": "2026-03-14",
    }
    packet = _morning()
    packet["verdict"]["swapSuggestion"] = swap
    silent = _brief("Because you are ready, the session stands. This would change it: rest.")
    check = check_brief(packet, silent)
    assert MISS_SWAP_UNNAMED in check.misses
    assert check.unnamed_swap == ("Tuesday", "Saturday")
    named = silent.replace("This would", "Home offers to move it to Saturday. This would")
    assert MISS_SWAP_UNNAMED not in check_brief(packet, named).misses

    seen: list[str] = []

    async def call(system: str, user: str) -> str:
        seen.append(user)
        return named

    _, record = await finish_brief(packet, silent, call=call)
    assert record["outcome"] == OUTCOME_REPAIRED
    ask = next(line for line in seen[0].splitlines() if "one tap" in line)
    assert "from Tuesday to Saturday" in ask
    # The ask carries no figure, so a repair that follows it adds none.
    assert not re.search(r"\d", ask)


def test_each_disruption_names_its_days_with_their_weekday() -> None:
    item = RecordedDisruption(
        reason="illness",
        start_date=date(2026, 3, 12),
        end_date=date(2026, 3, 15),
        first_morning=date(2026, 3, 12),
        last_morning=date(2026, 3, 15),
        basis="his answer to the check-in's symptom question",
    ).to_packet(as_of=date(2026, 3, 16))

    assert (item["startDay"], item["endDay"]) == ("Thursday 12 Mar", "Sunday 15 Mar")
    assert day_words(date(2026, 3, 14)) == "Saturday 14 Mar"


def test_the_brief_is_told_each_rule() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())

    assert "never with a word before it that changes it and never blended" in prompt
    assert "never work out a weekday yourself" in prompt
    assert "day 1 of 2 is today, his first easy day back, never an earlier day" in prompt
    assert "name that move in Today's call, by the day it moves to, as one tap on Home" in prompt
    assert "a half rounding up (52.5 is 53)" in prompt
    assert "never give last night's reading or any other figure as his usual" in prompt


# -- the call's openings after a quoted note (found by the 23 Dec eval) -----------------------


def test_a_because_sentence_after_a_quoted_note_is_found() -> None:
    """A sentence ending in his quoted note ('… in the legs."') still ends there.

    The 23 Dec eval failed two briefs whose "Because" sentence followed one ending in a
    closing quote: the opening pattern wanted the full stop straight before the space.
    """

    for close in ('"', "\u201d", "'", "\u2019", ")"):
        call = (
            f'You noted feeling "a little stiff in the legs.{close} Because your HRV has stayed '
            "down, the ride eases a little. This would change it: your HRV coming back."
        )
        result = check_brief(_morning(), _brief(call))
        assert "Because" not in result.missing_openings, close
        assert "call_shape" not in result.misses, close


def test_a_because_inside_a_sentence_still_does_not_count() -> None:
    call = (
        "Your HRV is down, because of the holiday, and the ride eases. This would change it: rest."
    )
    assert "Because" in check_brief(_morning(), _brief(call)).missing_openings

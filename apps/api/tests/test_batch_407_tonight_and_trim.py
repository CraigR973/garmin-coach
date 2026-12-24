"""Batch 407.3 and 407.4: the call's "Tonight:" sentence is the app's, and the trim holds.

407.3: the loop's reviewer found the brief swapping tonight's advice for one the packet did
not hold, with a cause it did not draw, and leaving the advice's evidence out. The app now
ends the call with ``tonightAdvice``'s own line and evidence whenever the morning has them,
the words the call on a day with no session already uses (Batch 396).

407.4: the call was over the cap in its first draft on 17 of 40 mornings, by about the
length of its "Tonight:" sentence (26 words on average); the app's sentence is not counted
against the model's cap, as the other lines the app places in the call are not. A repair
that clears some of the call's misses and adds none is kept, and "become" is a verb.
Every figure and date here is invented.
"""

from __future__ import annotations

from typing import Any

from src.services.brief_app_sections import (
    place_tonight,
    strip_written_tonight,
    tonight_sentence,
)
from src.services.brief_check import (
    MISS_CALL_SENTENCE,
    MISS_CALL_SHAPE,
    MISS_CALL_TOO_LONG,
    because_without_main_clause,
    check_brief,
)
from src.services.morning_output_contract import TODAYS_CALL_INSTRUCTION
from src.services.plain_words_repair import (
    OUTCOME_REJECTED,
    OUTCOME_REPAIRED,
    finish_brief,
    repair_brief,
)
from src.services.tonight_advice import ADVICE_FEEL, ADVICE_WORDS

FEEL = ADVICE_WORDS[ADVICE_FEEL]
SENTENCE = f"{FEEL['line']} {FEEL['evidence']}"

MORNING: dict[str, Any] = {
    "todaysCall": {
        "key": "take_the_edge_off",
        "headline": "Take the edge off",
        "readingWords": "Some fatigue",
        "line": "Ease the hard intervals.",
    },
    "tonightAdvice": {"key": ADVICE_FEEL, "rating": "mild", "reason": FEEL["reason"], **FEEL},
}
NO_ADVICE = {**MORNING, "tonightAdvice": None}

OPENING = "Take the edge off · Some fatigue"
BODY = (
    "Your HRV is below your usual and your resting heart rate is on it. Because you said you "
    "felt flat, the hard intervals come down a zone. This would change it: a better night."
)


def _brief(call_body: str) -> str:
    return (
        f"## Today's call\n\n{OPENING}\n\n{call_body}\n\n"
        "## Sleep and recovery\n\nYou slept 7 hours.\n"
    )


def _call(markdown: str) -> str:
    return markdown.split("## Today's call")[1].split("## Sleep and recovery")[0]


def test_the_sentence_is_the_advices_own_line_and_evidence() -> None:
    assert tonight_sentence(MORNING) == SENTENCE
    assert tonight_sentence(NO_ADVICE) == ""


async def test_the_call_ends_with_the_apps_sentence_in_place_of_the_models() -> None:
    written = _brief(
        BODY + " Tonight: add a breathwork session, since your pattern of 5 sessions "
        "supported a good score (90 last night)."
    )
    finished, _ = await finish_brief(MORNING, written, call=None)
    call = _call(finished)

    assert "breathwork" not in finished
    assert call.rstrip().endswith(SENTENCE)
    assert call.count("Tonight:") == 1
    assert "This would change it: a better night." in call


async def test_a_call_with_no_tonight_sentence_gets_the_apps() -> None:
    finished, _ = await finish_brief(MORNING, _brief(BODY), call=None)

    assert _call(finished).rstrip().endswith(SENTENCE)


async def test_a_morning_with_no_advice_keeps_the_models_own() -> None:
    own = " Tonight: keep the room cool, as you noted it ran warm."
    finished, _ = await finish_brief(NO_ADVICE, _brief(BODY + own), call=None)

    assert own.strip() in finished


def test_a_tonight_sentence_written_before_the_other_openings_leaves_them_whole() -> None:
    body = (
        "Because you said you felt flat, the hard intervals come down a zone. Tonight: rest "
        "well. This would change it: a better night."
    )
    stripped = strip_written_tonight(MORNING, _brief(body))

    assert "Tonight:" not in stripped
    assert "Because you said you felt flat, the hard intervals come down a zone." in stripped
    assert "This would change it: a better night." in stripped


def test_placing_twice_is_once_and_the_apps_own_call_keeps_its_one_sentence() -> None:
    placed = place_tonight(MORNING, _brief(BODY))
    assert place_tonight(MORNING, placed) == placed
    assert placed.count(FEEL["line"]) == 1

    rest_day = {
        **MORNING,
        "todaysCall": {
            "key": "rest_day",
            "headline": "Rest day",
            "readingWords": "Some fatigue",
            "line": "Nothing planned today.",
        },
        "verdict": {"graded": {"summary": "You said you felt flat."}},
    }
    app_written = (
        "## Today's call\n\nRest day · Some fatigue\n\nNothing planned today. You said you felt "
        f"flat.\n\n{SENTENCE}\n\n## Sleep and recovery\n\nFine.\n"
    )
    assert place_tonight(rest_day, app_written) == app_written


async def test_the_apps_sentence_is_not_counted_against_the_models_cap() -> None:
    # 112 words of the model's own, under the 120 cap; the app's sentence takes it over.
    more = 112 - len(OPENING.split()) - len(BODY.split())
    long_body = BODY + " " + " ".join(["More"] * more)
    seen: list[str] = []

    async def call(system: str, user: str) -> str:
        seen.append(user)
        return user

    finished, repaired = await finish_brief(MORNING, _brief(long_body), call=call)

    assert len(_call(finished).split()) > 120
    assert repaired == {"attempted": False}
    assert not seen
    assert MISS_CALL_TOO_LONG not in check_brief(MORNING, finished).misses
    # With no advice the model's own sentence is its words, and counts.
    own = long_body + " Tonight: " + " ".join(["rest"] * 30) + "."
    assert MISS_CALL_TOO_LONG in check_brief(NO_ADVICE, _brief(own)).misses


def test_become_is_a_verb_in_the_because_sentence() -> None:
    call = (
        "Because you're still easing back from last week's fever, the hard intervals become "
        "an easy spin instead."
    )
    assert because_without_main_clause(call) is None
    assert because_without_main_clause(call.replace("become", "becoming")) is not None
    # A past tense that is not "-ed" ends the "Because" clause where it belongs.
    said = "Because you said you felt flat, the hard intervals come down a zone."
    assert because_without_main_clause(said) is None
    # The two calls the check rightly found on 1 and 11 Nov are found still.
    assert because_without_main_clause(
        "Because your HRV and sleep sit inside your usual ranges, with nothing marked off."
    )


async def test_a_repair_that_clears_some_misses_and_adds_none_is_kept() -> None:
    long_body = (
        "Your HRV is below your usual. Because your HRV sits below your usual, with nothing "
        "else off. This would change it: a better night. " + " ".join(["More"] * 110)
    )
    before = check_brief(NO_ADVICE, _brief(long_body))
    assert {MISS_CALL_TOO_LONG, MISS_CALL_SENTENCE} <= set(before.misses)
    trimmed = (
        "Your HRV is below your usual. Because your HRV sits below your usual, with nothing "
        "else off. This would change it: a better night."
    )

    async def call(system: str, user: str) -> str:
        return _brief(trimmed)

    repaired_text, record = await repair_brief(NO_ADVICE, _brief(long_body), call=call)

    assert record["outcome"] == OUTCOME_REPAIRED
    assert record["missesAfter"] == [MISS_CALL_SENTENCE]
    assert "More More" not in repaired_text


async def test_a_repair_that_adds_a_miss_is_still_rejected() -> None:
    long_body = BODY + " " + " ".join(["More"] * 110)

    async def call(system: str, user: str) -> str:
        # Short enough now, but the "Because" sentence is gone.
        return _brief("Your HRV is below your usual. This would change it: rest.")

    text, record = await repair_brief(NO_ADVICE, _brief(long_body), call=call)

    assert record["outcome"] == OUTCOME_REJECTED
    assert MISS_CALL_SHAPE in record["missesAfter"]
    assert text == _brief(long_body)


def test_the_model_is_told_the_app_adds_tonight_and_to_write_none_saying_there_is_none() -> None:
    instruction = " ".join(TODAYS_CALL_INSTRUCTION.split())

    assert "the app adds tonightAdvice's own line and evidence at the end of this section" in (
        instruction
    )
    assert "never a sentence saying there is none" in instruction
    assert "no cause the packet does not draw" in instruction
    assert "tonightAdvice.line in its own words" not in instruction

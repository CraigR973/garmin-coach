"""Batch 414 — the words the app marks a ride with never reach a read.

The word check (Batch 382) looked for "packet", field names and statistics symbols. A ride
read could still open with a line on the "deviation verdict", because nothing looked for the
words the app marks a ride with. Now they are looked for in every read after exercise, in
the same one repair call, and Craig is told of any that are left.

Every sentence here is invented.
"""

from __future__ import annotations

import pytest

from src.services.internal_words import internal_words, marking_words
from src.services.plain_words_repair import (
    INTERNAL_WORDS_REPAIR_SYSTEM_PROMPT,
    OUTCOME_REJECTED,
    OUTCOME_REPAIRED,
    RepairCall,
    repair_internal_words,
)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("There is no deviation verdict to give.", ("deviation", "verdict")),
        ("There's no override call to judge.", ("no override call to judge",)),
        ("No choice to judge here; this was the plan.", ("no choice to judge",)),
        ("It sits inside the settling window from your holiday.", ("settling window",)),
        ("You are still in your settling period.", ("settling period",)),
        # Only the app's own fields are ever written as code.
        ("Neither block faded (`fade: false`).", ("`fade: false`",)),
        ("Per `rideDeviation.diverged`, a verdict.", ("`rideDeviation.diverged`", "verdict")),
        ("You overrode the plan, and it paid off.", ("overrode",)),
        ("It was a sanctioned change to the plan.", ("sanctioned",)),
        ("A coach-adjusted ride, an approved substitution.", ("coach-adjusted", "substitution")),
        ("See the interval-placement note.", ("interval-placement",)),
        ("There was a recording gap, or a data gap.", ("recording gap", "data gap")),
        ("Two efforts were ungraded.", ("ungraded",)),
        ("Nothing here is gradable.", ("gradable",)),
        ("On an Amber morning you eased it.", ("Amber",)),
        ("It was a Red day.", ("Red",)),
        ("Your readiness was Green this morning.", ("Green",)),
        ("If tomorrow is amber or worse, move it.", ("amber",)),
        ("On a red day, rest.", ("red day",)),
        ("This was a readiness-Red morning.", ("Red",)),
        ("A green-readiness day.", ("green-readiness",)),
    ],
)
def test_the_app_s_marking_is_found(text: str, found: tuple[str, ...]) -> None:
    assert marking_words(text) == found


@pytest.mark.parametrize(
    "text",
    [
        "You rode the session as planned, and every effort was on target.",
        "Any red flags, such as chest pain, mean stop. Red flags come first.",
        "Green light this morning, and you used it.",
        "This morning's green light held up.",
        "Have some green tea and red berries.",
        "Red meat tonight if you fancy it. Green vegetables too.",
        "You can substitute a walk for it.",
        "You approved the shorter ride and rode all of it.",
        "Graded exercise builds back slowly.",
        "Your execution was tidy, and the breathing protocol helped.",
        "There's a gap of two days before the next hard ride.",
        "With no power recorded there's no way to judge the effort.",
        "It should settle by 11 Jun. Things are settling.",
        "It was a good call, and you had a choice to make.",
        'You wrote "felt like a Red day, overrode it" and rode on.',
        "You wrote “Amber again, overriding”.",
    ],
)
def test_ordinary_words_and_his_own_are_left_alone(text: str) -> None:
    assert marking_words(text) == ()


def test_the_marking_is_only_looked_for_when_it_is_asked_for() -> None:
    """The brief and the review have their own rules for these words."""

    text = "The verdict was Amber."
    assert not internal_words(text).found
    found = internal_words(text, marking=True)
    assert found.words == ("verdict", "Amber")
    assert found.to_packet()["marking"] == ["verdict", "Amber"]


# -- the repair --------------------------------------------------------------------------

READ = (
    "**Rating:** Solid.\n\n"
    "There is no deviation verdict to give: it was the approved substitution, 25 min at "
    "112 bpm.\n\n"
    "On an Amber morning like today's, that was the right ride."
)
MENDED = (
    "**Rating:** Solid.\n\n"
    "You rode the easier ride you'd accepted, 25 min at 112 bpm.\n\n"
    "On a morning with some fatigue about, that was the right ride."
)


def _call(answer: str) -> tuple[list[tuple[str, str]], RepairCall]:
    seen: list[tuple[str, str]] = []

    async def call(system: str, user: str) -> str:
        seen.append((system, user))
        return answer

    return seen, call


async def test_one_call_rewords_the_marking_and_keeps_every_figure() -> None:
    seen, call = _call(MENDED)
    text, record = await repair_internal_words(READ, None, call=call, marking=True)
    assert text == MENDED
    assert record["outcome"] == OUTCOME_REPAIRED
    assert "wordsLeft" not in record
    assert len(seen) == 1
    assert seen[0][1].startswith("Words to remove: deviation, verdict, substitution, Amber.\n\n")
    assert seen[0][0] == INTERNAL_WORDS_REPAIR_SYSTEM_PROMPT


async def test_a_repair_that_clears_some_and_adds_none_is_kept_and_says_what_is_left() -> None:
    partly = MENDED.replace("On a morning with some fatigue about", "On an Amber morning")
    _, call = _call(partly)
    text, record = await repair_internal_words(READ, None, call=call, marking=True)
    assert text == partly
    assert record["outcome"] == OUTCOME_REPAIRED
    assert record["wordsLeft"] == ["Amber"]


@pytest.mark.parametrize(
    "answer",
    [
        READ,  # nothing cleared
        MENDED.replace("112", "113"),  # a figure changed
        MENDED.replace("the easier ride", "the sanctioned ride"),  # one cleared, another added
        "",
    ],
)
async def test_any_other_repair_is_thrown_away(answer: str) -> None:
    _, call = _call(answer)
    text, record = await repair_internal_words(READ, None, call=call, marking=True)
    assert text == READ
    assert record["outcome"] == OUTCOME_REJECTED


async def test_a_repair_changes_only_the_lines_that_held_a_word() -> None:
    """A trial repair of one word reworded three other lines, and put "I don't have tomorrow's
    session details" in front of tomorrow's session."""

    read = f"{READ}\n\n## Tomorrow\nTomorrow is an easy ride, 45 min.\n- Eat well tonight."
    answer = (
        f"{MENDED}\n\n## Tomorrow\nI don't have tomorrow's session in front of me: it is an easy "
        "ride, 45 min.\n- Have a proper meal tonight."
    )
    _, call = _call(answer)
    text, record = await repair_internal_words(read, None, call=call, marking=True)
    assert record["outcome"] == OUTCOME_REPAIRED
    assert text == (
        f"{MENDED}\n\n## Tomorrow\nTomorrow is an easy ride, 45 min.\n- Eat well tonight."
    )


async def test_only_the_sentence_that_held_the_word_is_taken_from_the_repair() -> None:
    """A read's paragraph is one line, so a trial repair could still put "I don't have
    tomorrow's session in front of me" at the front of the paragraph that gave it."""

    read = (
        "## Tomorrow\nTomorrow is an easy ride, 45 min. Nothing today gets in its way. "
        "There is no `nextHardRide` to move.\n\n## Tonight\nEat well."
    )
    answer = (
        "## Tomorrow\nI don't have tomorrow's session in front of me, but tomorrow is an easy "
        "ride, 45 min. Nothing today gets in its way.\n\n## Tonight\nEat well."
    )
    _, call = _call(answer)
    text, record = await repair_internal_words(read, None, call=call, marking=True)
    assert record["outcome"] == OUTCOME_REPAIRED
    assert text == (
        "## Tomorrow\nTomorrow is an easy ride, 45 min. Nothing today gets in its way.\n\n"
        "## Tonight\nEat well."
    )


async def test_a_sentence_the_repair_put_in_does_not_push_another_out_of_its_place() -> None:
    read = "Nothing today gets in its way. There is no `nextHardRide` to move."
    _, call = _call("I have no session to go on. Nothing today gets in its way at all.")
    text, record = await repair_internal_words(read, None, call=call, marking=True)
    assert record["outcome"] == OUTCOME_REPAIRED
    assert text == "Nothing today gets in its way."


async def test_a_heading_and_a_numbered_item_are_kept_whole() -> None:
    read = "## Your deviation\nYou rode 45 min.\n\n1. Eat well.\n2. The packet has no plan for it."
    _, call = _call("## Your ride\nYou rode 45 min.\n\n1. Eat well.\n2. No plan is on file.")
    text, _ = await repair_internal_words(read, None, call=call, marking=True)
    assert text == "## Your ride\nYou rode 45 min.\n\n1. Eat well.\n2. No plan is on file."


async def test_a_repair_that_moved_a_figure_between_sentences_is_taken_as_it_came() -> None:
    read = "You rode 45 min. The deviation was a good call."
    answer = "You rode the easier ride. It was 45 min and a good call."
    _, call = _call(answer)
    text, record = await repair_internal_words(read, None, call=call, marking=True)
    assert record["outcome"] == OUTCOME_REPAIRED
    assert text == answer


async def test_a_line_that_only_said_there_was_nothing_to_judge_can_go() -> None:
    read = "**Rating:** Solid.\n\nThere's no override call to judge.\n\nYou rode 25 min at 112 bpm."
    _, call = _call("**Rating:** Solid.\n\nYou rode 25 min, at 112 bpm.")
    text, record = await repair_internal_words(read, None, call=call, marking=True)
    assert record["outcome"] == OUTCOME_REPAIRED
    assert "judge" not in text
    assert "25 min" in text and "112 bpm" in text


async def test_a_line_the_repair_adds_of_its_own_is_dropped() -> None:
    _, call = _call(f"{MENDED}\n\nKeep it up!")
    text, _ = await repair_internal_words(READ, None, call=call, marking=True)
    assert text == MENDED


def test_the_repair_is_told_what_to_say_instead() -> None:
    prompt = " ".join(INTERNAL_WORDS_REPAIR_SYSTEM_PROMPT.split())
    for said in ("as planned", "accepted", "recovered", "some fatigue", "still recovering"):
        assert said in prompt
    assert "never his own quoted words" in prompt
    # An example sentence here came back in two trial repairs, in front of the very facts it
    # says are missing.
    assert "in front of me" not in prompt

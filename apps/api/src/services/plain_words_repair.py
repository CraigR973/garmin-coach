"""One repair call for a read that slipped a statistics word (Batch 369.2).

"median" reached 4 of 6 briefs after the plain-words rule shipped (Decision #440) and
twice in the 1 Nov review, after Mark had asked about the word twice (ST363-08b,
UX362-04). The rule's own detectors only logged. A read that still carries one of
``coach_policy.STATISTICS_WORDING_LEAKS`` gets one small repair call (about $0.01): the
same markdown back with only the offending sentences said in his words. A brief gets the
same call for a call over the cap, or for a word of the engine's he is never shown
("verdict", a colour), which the check already finds (Batch 318). Batch 377 adds three:
"domain" or "autonomic", the six-week readiness trend said again inside the call, and a
call missing its "Because" or "This would change it:" opening.

The repair is kept only if the words are gone **and** every figure in the read is
unchanged; otherwise the original stands and the miss is recorded. Mark is never left
waiting on it: a failed call keeps the original. A reply wrapped whole in one code block
is taken out of it before those checks (:func:`unfenced`, Decision #501).

:func:`finish_brief` is what Mark reads: the brief less any copy of the app's readiness
line, after at most one repair, with the line placed by the app (Batch 377.1). The
pipeline and the brief eval both finish a brief there.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import date
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Final

from src.services.brief_app_sections import (
    place_app_sections,
    place_tonight,
    strip_empty_question,
    strip_written_tonight,
)
from src.services.coach_policy import STATISTICS_WORDING_LEAKS, statistics_wording_leaks
from src.services.disruption_cause import place_cause_line, strip_cause_line
from src.services.dumbbell_line import place_dumbbell_line, strip_dumbbell_line
from src.services.holiday_return import place_return_line, strip_return_line
from src.services.hrv_usual import correct_usual_hrv
from src.services.internal_words import internal_words
from src.services.morning_output_contract import place_readiness_line, strip_readiness_line
from src.services.return_floor_line import place_floor_line, strip_floor_line
from src.services.thermal_lines import place_thermal_lines, strip_thermal_lines

if TYPE_CHECKING:
    from src.services.anthropic_text import AnthropicTextResult

#: A date in figures, as the app stores it (``2026-12-11``), and not part of a timestamp.
_DATE_IN_FIGURES: Final = re.compile(r"(?<![\d-])(20\d{2})-(\d{2})-(\d{2})(?![\d:T-])")


def plain_dates(markdown: str) -> tuple[str, list[str]]:
    """``markdown`` with each date in figures written as a day and a short month (Batch 404.6).

    ``2026-12-11`` becomes ``11 Dec``, the way the app writes a date everywhere he reads one.
    The 7 Dec dry run of the reads on Batch 404's prompts gave a settle date as the record
    stores it ("through 2026-12-11"); no brief or read since 1 Oct had written one. The repair
    call cannot make this change, because it keeps every figure, so it is made in code. A
    string that is not a real date is left as it is. Returns the text and the dates rewritten.
    Pure.
    """

    rewritten: list[str] = []

    def _plain(match: re.Match[str]) -> str:
        try:
            day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return match.group(0)
        rewritten.append(match.group(0))
        return f"{day.day} {day.strftime('%b')}"

    return _DATE_IN_FIGURES.sub(_plain, markdown), rewritten


REPAIR_SYSTEM_PROMPT: Final = """You edit a short coaching note written to Mark, a \
57-year-old cyclist, so that it speaks in plain words. Rewrite only the sentences that use \
the words named, saying the same thing in his words: "your usual", "your usual range", \
"over four mornings". Keep every heading, every figure and every other sentence exactly \
as written. Return only the markdown."""
#: Room for the whole read back with its thinking. Sonnet 5 thinks when a request leaves
#: thinking out, and on the 28 Oct replay a 4,000-token repair ran out before it finished.
REPAIR_MAX_TOKENS: Final = 16000
#: A small edit, but a trim has to count its words: at low effort the 3 Nov replay's
#: repairs thought not at all, and one left the call over the cap.
REPAIR_EFFORT: Final = "medium"

OUTCOME_REPAIRED: Final = "repaired"
OUTCOME_REJECTED: Final = "rejected"
OUTCOME_ERROR: Final = "error"

_FIGURE = re.compile(r"\d+(?:\.\d+)?")

#: How like a sentence of the read one of the reply's must be to stand for it.
_ALIKE: Final = 0.4

#: ``(system prompt, user prompt) -> the model's markdown``.
RepairCall = Callable[[str, str], Awaitable[str]]


def _figures(markdown: str) -> list[str]:
    return sorted(_FIGURE.findall(markdown))


#: A reply wrapped whole in one code block: a fence line first ("```", "```markdown" or
#: "```md") and a closing fence last. A ride read's repair came back that way on 10 Nov 2026
#: and passed every check, so it was stored as it came and the page showed raw markdown in
#: a code box (Decision #501).
_WHOLE_FENCE: Final = re.compile(
    r"\A```[ \t]*(?:markdown|md)?[ \t]*\n(?P<body>.*)\n[ \t]*```\Z", re.DOTALL | re.IGNORECASE
)


def unfenced(reply: str) -> str:
    """The reply, stripped, less one code block wrapped round the whole of it.

    Only a single markdown (or bare) fence round everything comes off. A reply with a code
    block inside it, with words outside the fence, or with any other kind of fence is
    returned stripped and otherwise as it came.
    """

    text = reply.strip()
    match = _WHOLE_FENCE.match(text)
    if match is None or "```" in match.group("body"):
        return text
    return match.group("body").strip()


def take_reply(reply: str, record: dict[str, Any]) -> str:
    """The repair's reply as the markdown to check and keep. ``record`` notes a code block
    taken off it (``unfenced``), so how often the model wraps one can be counted."""

    text = unfenced(reply)
    if text != reply.strip():
        record["unfenced"] = True
    return text


def _leaked_words(markdown: str) -> list[str]:
    """The statistics words as the read wrote them ("standard deviations", not the label)."""

    return sorted(
        {
            match.group(0).lower()
            for _, pattern in STATISTICS_WORDING_LEAKS
            for match in pattern.finditer(markdown)
        }
    )


async def repair_statistics_words(markdown: str, *, call: RepairCall) -> tuple[str, dict[str, Any]]:
    """``(the markdown to store, what happened)``; one call at most, never raises."""

    leaks = statistics_wording_leaks(markdown)
    if not leaks:
        return markdown, {"attempted": False}
    record: dict[str, Any] = {"attempted": True, "words": list(leaks)}
    user_prompt = f"Words to remove: {', '.join(_leaked_words(markdown))}.\n\n{markdown}"
    try:
        repaired = take_reply(await call(REPAIR_SYSTEM_PROMPT, user_prompt), record)
    except Exception as exc:  # noqa: BLE001 - the original read always stands
        return markdown, {**record, "outcome": OUTCOME_ERROR, "error": type(exc).__name__}
    left = statistics_wording_leaks(repaired)
    if left or not repaired or _figures(repaired) != _figures(markdown):
        return markdown, {**record, "outcome": OUTCOME_REJECTED, "wordsLeft": list(left)}
    return repaired, {**record, "outcome": OUTCOME_REPAIRED}


INTERNAL_WORDS_REPAIR_SYSTEM_PROMPT: Final = """You edit a short coaching note written to \
Mark, a 57-year-old cyclist, so that it never uses the app's own words for the information it \
was given. Rewrite only the sentences that use the words named, saying the same thing as the \
fact itself, in plain words: "your planned sessions", "your check-in", "the numbers from the \
ride", never "the packet", a field name or where a figure was kept. If a sentence only \
describes where the information came from, or says there was none of something, leave it \
out unless it tells him what is not known. For a word the app marks a ride with, say to him \
what he did: "you rode it as planned", "you rode the easier ride you accepted" or "you chose a \
different one"; a sentence that only says there is nothing to judge can go. For a colour, say \
how he was that morning: recovered, some fatigue about, or still recovering. For a gap in the \
data, say what was not recorded or could not be measured. For a settling window or period, \
say only when it should have settled by. Reword the app's words, never his own quoted \
words. Keep every heading, every figure and every other sentence exactly as written. Return \
only the markdown."""


#: A sentence, a heading or a list item ("2." is not a sentence), with the space or line
#: breaks after it.
SENTENCE: Final = re.compile(r"(?P<said>\S.*?)(?P<gap>(?<=[.!?])(?<!\d\.)[ \t]+|\s*\n\s*|\s*\Z)")


def _named_sentences_only(markdown: str, repaired: str, words: Iterable[str]) -> str:
    """The repair, with every sentence that held none of ``words`` put back as it was.

    It is asked to leave the rest alone and does not always: a trial repair of one word
    reworded three other lines, and two put "I don't have tomorrow's session in front of me"
    before tomorrow's session.
    """

    named = [word.lower().replace(" ", "") for word in words]

    def held(said: str) -> bool:
        plain = said.lower().replace(" ", "")
        return any(word in plain for word in named)

    before = [(match["said"], match["gap"]) for match in SENTENCE.finditer(markdown)]
    old = [said for said, _ in before]
    new = [match["said"] for match in SENTENCE.finditer(repaired)]
    kept: list[tuple[str, str]] = []
    for _tag, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        instead = _in_place_of(old[i1:i2], new[j1:j2])
        for index, (said, gap) in enumerate(before[i1:i2]):
            if held(said):
                said = instead.get(index, "")
            if said:
                kept.append((said, gap))
            elif kept and "\n" in gap and "\n" not in kept[-1][1]:
                # The last sentence of a paragraph went, and its break stays.
                kept[-1] = (kept[-1][0], gap)
    return "".join(said + gap for said, gap in kept).strip()


def _in_place_of(old: Sequence[str], new: Sequence[str]) -> dict[int, str]:
    """Which of the reply's sentences stands for which of the read's: the likest first, then,
    when it has as many, the one in the same place. One that stands for none was its own."""

    pairs = sorted(
        ((_likeness(was, now), -i, -j) for i, was in enumerate(old) for j, now in enumerate(new)),
        reverse=True,
    )
    found: dict[int, str] = {}
    left = set(range(len(new)))
    for alike, i, j in pairs:
        if alike >= _ALIKE and -i not in found and -j in left:
            found[-i] = new[-j]
            left.remove(-j)
    if len(old) == len(new):
        for index in left:
            found.setdefault(index, new[index])
    return found


def _likeness(one: str, other: str) -> float:
    """The words two sentences share, from 0 to 1; a heading only ever stands for a heading."""

    if one.startswith("#") != other.startswith("#"):
        return 0
    if one.startswith("#"):
        return 1
    words, others = (set(re.findall(r"\w+", said.lower())) for said in (one, other))
    return 2 * len(words & others) / max(len(words) + len(others), 1)


async def repair_internal_words(
    markdown: str,
    packet: Mapping[str, Any] | None,
    *,
    call: RepairCall,
    prompt_text: str = "",
    marking: bool = False,
) -> tuple[str, dict[str, Any]]:
    """One repair call for a read that used the app's own words (Batch 382).

    ``(the markdown to store, what happened)``; at most one call, and it never raises. Kept
    only if every figure in the read is unchanged and none of those words are left or,
    since Batch 414, some are gone and none is new (``wordsLeft`` names the rest); otherwise
    the original stands and the miss is recorded, because Mark is never held up for a
    wording fix. Only the sentences that held a word are taken from the reply. ``marking``
    also looks for the words the app marks a ride with.
    """

    found = internal_words(markdown, packet, prompt_text=prompt_text, marking=marking)
    if not found.found:
        return markdown, {"attempted": False}
    record: dict[str, Any] = {"attempted": True, "internalWords": found.to_packet()}
    user_prompt = f"Words to remove: {', '.join(found.words)}.\n\n{markdown}"
    try:
        repaired = take_reply(await call(INTERNAL_WORDS_REPAIR_SYSTEM_PROMPT, user_prompt), record)
    except Exception as exc:  # noqa: BLE001 - the original read always stands
        return markdown, {**record, "outcome": OUTCOME_ERROR, "error": type(exc).__name__}
    were = {word.lower() for word in found.words}
    # As little of the reply as will do; all of it when it moved a figure between sentences.
    for text in (_named_sentences_only(markdown, repaired, found.words), repaired):
        left = internal_words(text, packet, prompt_text=prompt_text, marking=marking)
        fewer = {word.lower() for word in left.words} < were
        if text and fewer and _figures(text) == _figures(markdown):
            kept: dict[str, Any] = {**record, "outcome": OUTCOME_REPAIRED}
            if left.found:
                kept["wordsLeft"] = list(left.words)
            return text, kept
    return markdown, {
        **record,
        "outcome": OUTCOME_REJECTED,
        "wordsLeft": list(left.words),
        "figuresChanged": _figures(repaired) != _figures(markdown),
    }


async def anthropic_repair_result(system_prompt: str, user_prompt: str) -> AnthropicTextResult:
    """The production repair call: the configured model and thinking, at low effort."""

    from src.config import settings
    from src.services.anthropic_text import configured_thinking, generate_anthropic_text

    return await generate_anthropic_text(
        api_key=settings.anthropic_api_key,
        model_name=settings.anthropic_model,
        max_tokens=REPAIR_MAX_TOKENS,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        error_cls=RuntimeError,
        thinking=configured_thinking(),
        effort=REPAIR_EFFORT,
    )


async def anthropic_repair_call(system_prompt: str, user_prompt: str) -> str:
    """The :data:`RepairCall` the brief and the review make in production."""

    return (await anthropic_repair_result(system_prompt, user_prompt)).output_markdown


#: Batch 369.2 (Craig, 3 Nov): an over-long call is trimmed under the 120 cap. Batch 377.3:
#: asked for at most 110, the trim left 2 of 6 long calls over 120 and the ones kept landed
#: at 114 and 116, so it is asked for a margin it can overshoot into.
CALL_TRIM_WORDS: Final = 95

BRIEF_REPAIR_SYSTEM_PROMPT: Final = f"""You edit a morning brief written to Mark, a \
57-year-old cyclist. Make only the changes listed. To shorten the "Today's call" section: \
cut it to at most {CALL_TRIM_WORDS} words, keep its first line exactly, keep what the call \
is and why, and add no figure that is not already in it. Whatever you change, the call's \
sentences that begin "Because", "This would change it:" and "Tonight:" keep those \
openings. To remove a word: rewrite only the sentences that use it, in his words ("your \
usual", "your usual range", "over four mornings", "today's call"; for "domain" or \
"autonomic", say what it measures: your HRV and resting heart rate, your sleep, your \
training load, how you feel; for a word the app uses about its own information, such as \
"packet" or a field name, say the fact itself: "I only have today's planned sessions", \
not "the packet only has today's sessions"). Keep every other heading, figure and \
sentence exactly as written. Return only the whole brief's markdown."""


def _call_and_rest(markdown: str) -> tuple[str, str]:
    """``(the call section's body, everything else)``; the call is empty when absent."""

    from src.services.brief_check import _is_call, _sections

    call = next((body for heading, body in _sections(markdown) if _is_call(heading)), "")
    return call, markdown.replace(call, "", 1) if call else markdown


def _subset(smaller: list[str], larger: list[str]) -> bool:
    pool = list(larger)
    for item in smaller:
        if item not in pool:
            return False
        pool.remove(item)
    return True


async def repair_brief(
    packet: Mapping[str, Any], markdown: str, *, call: RepairCall
) -> tuple[str, dict[str, Any]]:
    """One repair call for a brief whose call runs long or that slipped a word he is never
    shown: a statistics word, or "verdict" or a colour (the 31 Oct replay wrote "the
    graded verdict"). Batch 377: also "domain" or "autonomic", the readiness trend said
    again inside the call, and a call without its "Because" or "This would change it:".

    Kept only if the check then finds none of those misses, the call's first line is
    unchanged, nothing outside the call changes a figure, and the call holds no figure it
    did not; so a repair that drops one of the call's openings is not kept. Batch 407: also
    his check-in word with a word before it that changes it, a reading outside his usual
    range said to be inside it, and the morning's suggested move left out of the call; and
    a repair that clears some of the misses and adds none is kept.
    """

    from src.services.brief_check import (
        MISS_CALL_OPENING,
        MISS_CALL_SENTENCE,
        MISS_CALL_SHAPE,
        MISS_CALL_TOO_LONG,
        MISS_CHECKIN_WORD,
        MISS_COLOUR_WORDS,
        MISS_ENGINE_WORDS,
        MISS_INTERNAL_WORDS,
        MISS_RANGE_CLAIM,
        MISS_READINESS_IN_CALL,
        MISS_STATISTICS_WORDS,
        MISS_SWAP_UNNAMED,
        check_brief,
    )

    fixable = {
        MISS_CALL_TOO_LONG,
        MISS_STATISTICS_WORDS,
        MISS_COLOUR_WORDS,
        MISS_ENGINE_WORDS,
        MISS_INTERNAL_WORDS,
        MISS_READINESS_IN_CALL,
        MISS_CALL_SHAPE,
        MISS_CALL_SENTENCE,
        MISS_CHECKIN_WORD,
        MISS_RANGE_CLAIM,
        MISS_SWAP_UNNAMED,
    }
    before = check_brief(packet, markdown)
    misses = [miss for miss in before.misses if miss in fixable]
    if not misses:
        return markdown, {"attempted": False}
    record: dict[str, Any] = {"attempted": True, "misses": misses}
    asks = []
    if MISS_CALL_TOO_LONG in misses and before.call_words is not None:
        asks.append(
            f'Shorten the "Today\'s call" section from {before.call_words} words to at most '
            f"{CALL_TRIM_WORDS}: cut at least {before.call_words - CALL_TRIM_WORDS} words."
        )
    if MISS_READINESS_IN_CALL in misses:
        asks.append(
            'Take the six-week readiness trend out of the "Today\'s call" section: the app '
            "adds that line under the next heading itself."
        )
    if MISS_CALL_SHAPE in misses:
        says = {"Because": "why", "This would change it:": "what would change the call"}
        asks.append(
            'In the "Today\'s call" section, '
            + "; ".join(
                f'begin the sentence that says {says.get(opening, "it")} with "{opening}"'
                for opening in before.missing_openings
            )
            + "."
        )
    if MISS_CALL_SENTENCE in misses:
        # Batch 386 (option a): the "Because…" sentence says why and stops. The words of this
        # ask are a draft for Craig's sign-off (docs/drafts/2026-11-11-batch-386-wording.md).
        asks.append(
            'In the "Today\'s call" section, the sentence that begins "Because" has no main '
            "clause: it says why and stops. Finish that same sentence, after a comma, with "
            "what it means for today's session, as the rest of the brief already says it "
            '(for example "the ride stands as planned"). Add no figure.'
        )
    # Batch 407: the asks below, signed off by Craig 23 Dec
    # (docs/drafts/2026-12-16-batch-407-wording.md).
    for phrase in before.checkin_words:
        label = phrase.rsplit(" ", 1)[-1].strip("\"'")
        asks.append(
            f'Give his check-in word exactly as he chose it, "you said you felt {label}", never '
            f'with a word before it that changes it (the brief says "{phrase}"); anything his '
            "note adds goes in a sentence of its own."
        )
    for sentence, measure, position in before.range_claims:
        asks.append(
            f'In the sentence "{sentence}", his {measure} is {position} his usual range, not '
            "inside it: say that in the same sentence, and change no figure."
        )
    if MISS_SWAP_UNNAMED in misses and before.unnamed_swap is not None:
        hard_day, move_to = before.unnamed_swap
        moved = f"from {hard_day} to {move_to}" if hard_day else f"to {move_to}"
        asks.append(
            'In the "Today\'s call" section, say in a few words that Home offers, in one tap, to '
            f"move the hard session {moved} and bring the easier one forward. Add no figure."
        )
    words = [
        *_leaked_words(markdown),
        *before.colour_words,
        *before.engine_words,
        *before.internal_words,
    ]
    if words:
        asks.append(f"Remove the words: {', '.join(words)}.")
    try:
        repaired = take_reply(
            await call(BRIEF_REPAIR_SYSTEM_PROMPT, "\n".join(asks) + "\n\n" + markdown), record
        )
    except Exception as exc:  # noqa: BLE001 - the original brief always stands
        return markdown, {**record, "outcome": OUTCOME_ERROR, "error": type(exc).__name__}
    # Batch 396: the app's own sections go back first, so a repair that touched one is judged
    # (and kept or not) on what he would read.
    repaired = place_app_sections(packet, repaired) if repaired else repaired
    after = check_brief(packet, repaired)
    old_call, old_rest = _call_and_rest(markdown)
    new_call, new_rest = _call_and_rest(repaired)
    first_line = old_call.strip().splitlines()[0] if old_call.strip() else ""
    # Each reason a repair is not kept, named, so a rejection can be read afterwards (the
    # 3 Nov replay rejected one with no miss left and could not say why).
    # Batch 407: a repair that clears some of the misses it was asked to and adds none is
    # kept, so a mended length is not thrown away for a miss the draft already had.
    watched = fixable | {MISS_CALL_OPENING}
    left = set(after.misses) & watched
    reasons = {
        "empty": not repaired,
        "missesLeft": bool(left) and not left < (set(before.misses) & watched),
        "firstLineChanged": bool(first_line) and not new_call.strip().startswith(first_line),
        "figuresOutsideCallChanged": _figures(new_rest) != _figures(old_rest),
        "newFigureInCall": not _subset(_figures(new_call), _figures(old_call)),
    }
    failed = [reason for reason, applies in reasons.items() if applies]
    if failed:
        return markdown, {
            **record,
            "outcome": OUTCOME_REJECTED,
            "failed": failed,
            "missesAfter": list(after.misses),
        }
    kept: dict[str, Any] = {
        **record,
        "outcome": OUTCOME_REPAIRED,
        "callWordsAfter": after.call_words,
    }
    if left:
        kept["missesAfter"] = [miss for miss in after.misses if miss in watched]
    return repaired, kept


async def finish_brief(
    packet: Mapping[str, Any], markdown: str, *, call: RepairCall | None
) -> tuple[str, dict[str, Any]]:
    """``(the brief Mark reads, what the repair did)`` (Batch 377.1).

    Any copy of the app's readiness line is taken out first, so the repair never trims
    or moves it, then the one repair call (when there is a ``call``), then the line is
    placed on the mornings it is due. Batch 396: the sections the app writes itself (the
    metrics list, the call on a day with no session, the call's first line) are placed
    before the repair, so it is never paid to mend words nobody will read. Batch 404: the
    line naming a holiday as the likely cause is the app's too, and is handled as the
    readiness line is: any copy taken out first, the line placed after the repair.
    Batch 405: and so is the line on the day's dumbbell session, placed after it. Batch 406:
    and the line on his first mornings home after a holiday, between those two (Batch 408:
    followed by the line on a hard session that repeats his last one). Batch 407:
    and the lines on the bedroom and the wind that open "Thermal / environment", and the
    call's "Tonight:" sentence on a morning with tonight's advice, placed first after the
    repair so it ends the call.
    """

    stripped = strip_written_tonight(
        packet,
        strip_thermal_lines(
            strip_dumbbell_line(
                strip_floor_line(
                    strip_return_line(strip_cause_line(strip_readiness_line(packet, markdown)))
                )
            )
        ),
    )
    # Batch 415: a question section saying he asked nothing goes, before the repair is paid
    # to mend it.
    stripped = strip_empty_question(stripped)
    # Batch 407.7: his usual HRV said one way, corrected in code (the repair keeps figures).
    stripped, corrected = correct_usual_hrv(packet, stripped)
    text = place_app_sections(packet, stripped)
    repaired: dict[str, Any] = {"attempted": False}
    if call is not None:
        text, repaired = await repair_brief(packet, text, call=call)
    if corrected:
        repaired = {**repaired, "hrvUsualCorrected": corrected}
    text = place_tonight(packet, text)
    placed = place_return_line(packet, place_cause_line(packet, place_readiness_line(packet, text)))
    # Batch 408: the line on a hard session that repeats his last one, after the return line.
    placed = place_floor_line(packet, placed)
    placed = place_thermal_lines(packet, place_dumbbell_line(packet, placed))
    # Batch 419: last, since the repair can bring a wrong day or a warm room in too. Imported
    # here because the check splits sentences with this module's ``SENTENCE``.
    from src.services.brief_fact_check import check_brief_facts

    placed, put_right = check_brief_facts(placed, packet)
    if put_right:
        repaired = {**repaired, "factCheck": put_right}
    return placed, repaired

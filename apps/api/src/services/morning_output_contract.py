"""Packet-derived structure for a complete morning brief (Batch 244)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MorningOutputSection:
    """One markdown section required by the evidence in a morning packet."""

    section_id: str
    heading: str
    instruction: str

    def to_packet(self) -> dict[str, str]:
        return {
            "id": self.section_id,
            "heading": self.heading,
            "instruction": self.instruction,
        }


#: Batch 313: the brief's call section, named as Home and the push name it.
TODAYS_CALL_HEADING = "Today's call"

#: Batch 318: the call section comes first and says what to do, why and what would change
#: it in under a minute. 5 Oct's brief put it last of six, after about 900 words.
CALL_SECTION_MAX_WORDS = 120
#: Craig, 29 Oct: the call aims for this many words, so it lands under the limit. Batch
#: 369 (Craig, 3 Nov): 100 became 80, because at "about 100" the call still landed at
#: 114–133 words on 4 of 5 replayed mornings.
CALL_SECTION_TARGET_WORDS = 80

#: Batch 318: the call section's instruction. Draft for Craig's sign-off
#: (docs/drafts/2026-10-29-batch-318-wording.md describes the shape it asks for).
TODAYS_CALL_INSTRUCTION = (
    "Write this section first, before every other section. Its first line is "
    "todaysCall.headline and todaysCall.readingWords exactly as they are stored, separated "
    'by " · " (when the headline is "Easy riding only", the headline alone: no reading). '
    # Craig, 29 Oct: aim short, so the 120-word check has room (the first evaluation's
    # misses were all length).
    f"Then, in about {CALL_SECTION_TARGET_WORDS} words for the whole section and never more "
    f"than {CALL_SECTION_MAX_WORDS}, not counting the lines the app adds: two or three of his "
    "own numbers against his usual, the ones verdict.graded names; one sentence that begins "
    '"Because", says why in his words, and ends with what that means for today\'s session '
    '(for example "…, the ride stands as planned"), never "domain" or "autonomic"; and one '
    'sentence that begins "This would change it:" and says what would move the call. '
    # Batch 407: the app places tonight's advice itself (brief_app_sections.place_tonight).
    'When the packet carries tonightAdvice, write no "Tonight:" sentence: the app adds '
    "tonightAdvice's own line and evidence at the end of this section. When it carries none, "
    'end with one sentence that begins "Tonight:" with one thing for tonight that the packet '
    "supports, and no cause the packet does not draw, or with nothing (never a sentence "
    "saying there is none). Quote "
    "only figures the packet holds. Never write Green, Amber, Red or verdict. If he asked "
    "a question, its answer goes straight after this section under its own "
    '"## Your question" heading, never inside this section; everything else goes in the '
    "sections below."
)

_SLEEP_STAGE_FIELDS = {
    "remSleepMin": "REM",
    "deepSleepMin": "deep sleep",
    "lightSleepMin": "light sleep",
    "awakeSleepMin": "awake time",
}


def required_morning_output_sections(
    context_packet: Mapping[str, Any],
) -> tuple[MorningOutputSection, ...]:
    """Derive the output contract from the sections the packet actually carries.

    The old prompt named four sections permanently. That was correct when the
    packet had four jobs, then became a silent deletion instruction as experiment
    results and chronic actions were added. This contract grows and shrinks with
    the packet instead: a holiday packet with no bedroom review does not demand
    one, while a packet carrying active experiments cannot silently omit them.
    """

    sections: list[MorningOutputSection] = []
    if _mapping(context_packet.get("verdict")):
        # Batch 313: the section is today's call, in the words Home shows (signed off by
        # Craig on Mark's behalf, 4 Oct 2026). Batch 318: it leads, and it is short.
        sections.append(
            MorningOutputSection(
                section_id="todays_call",
                heading=TODAYS_CALL_HEADING,
                instruction=TODAYS_CALL_INSTRUCTION,
            )
        )
    sleep = _mapping(context_packet.get("sleep"))
    if sleep:
        stage_labels = [
            label for field, label in _SLEEP_STAGE_FIELDS.items() if sleep.get(field) is not None
        ]
        stage_instruction = ""
        if stage_labels:
            stage_instruction = (
                " Include the recorded stage detail for "
                + ", ".join(stage_labels)
                + "; do not collapse it into the total or score."
            )
        sections.append(
            MorningOutputSection(
                section_id="sleep_and_recovery",
                heading="Sleep and recovery",
                instruction=(
                    "Summarise last night's recorded sleep and recovery evidence."
                    f"{stage_instruction}"
                ),
            )
        )

    metrics = context_packet.get("metricsVsBaselines")
    if _non_empty_sequence(metrics):
        sections.append(
            MorningOutputSection(
                section_id="metrics_vs_baselines",
                heading="Metrics vs baselines",
                instruction="Compare the supplied current values with their supplied baselines.",
            )
        )

    environment = _mapping(context_packet.get("environment"))
    if environment.get("thermalReview") is not None:
        sections.append(
            MorningOutputSection(
                section_id="thermal_environment",
                heading="Thermal / environment",
                # Batch 407: the app writes the room's figures (``thermal_lines``).
                instruction=(
                    "The app writes the room's figures as this section's first lines: say "
                    "in a sentence or two what the night's flags mean for his sleep, with no "
                    "figure."
                ),
            )
        )

    experiments = _mapping(context_packet.get("experimentLoop")).get("experiments")
    if _non_empty_sequence(experiments):
        sections.append(
            MorningOutputSection(
                section_id="experiment_update",
                heading="Experiment update",
                instruction=(
                    "Report the relevant deterministic experiment evaluations, each in the words "
                    "of its plain.summary."
                ),
            )
        )

    chronic_items = _mapping(context_packet.get("chronicSuggestions")).get("items")
    if _non_empty_sequence(chronic_items):
        sections.append(
            MorningOutputSection(
                section_id="chronic_pattern_actions",
                heading="Chronic pattern actions",
                instruction=(
                    "Explain each supplied chronic suggestion and include every action it carries; "
                    "do not invent or replace an action."
                ),
            )
        )

    return tuple(sections)


def morning_output_contract_packet(context_packet: Mapping[str, Any]) -> list[dict[str, str]]:
    """Serializable contract stored beside the other prompt metadata."""

    return [section.to_packet() for section in required_morning_output_sections(context_packet)]


def morning_output_contract_prompt(context_packet: Mapping[str, Any]) -> str:
    """Render exact, inspectable markdown requirements for the generation prompt."""

    sections = required_morning_output_sections(context_packet)
    lines = [
        "Required output contract:",
        "Include every section below in this order, using each exact `##` heading. Do not merge "
        "or omit a required section.",
    ]
    lines.extend(f"- `## {section.heading}`: {section.instruction}" for section in sections)
    return "\n".join(lines)


def missing_morning_output_sections(
    context_packet: Mapping[str, Any], output_markdown: str
) -> tuple[str, ...]:
    """Return required section ids absent from generated markdown.

    This is deliberately structural rather than an LLM judge. Exact headings are
    part of the generation contract, so the check is cheap, deterministic and
    suitable for an operator warning on every generation.
    """

    headings = {
        _normalize_heading(match.group("heading"))
        for match in re.finditer(
            r"^\s{0,3}#{1,6}\s+(?P<heading>.+?)\s*#*\s*$",
            output_markdown,
            flags=re.MULTILINE,
        )
    }
    missing: list[str] = []
    for section in required_morning_output_sections(context_packet):
        required = _normalize_heading(section.heading)
        if not any(actual == required or actual.startswith(f"{required} ") for actual in headings):
            missing.append(section.section_id)
    return tuple(missing)


# -- Batch 377.1: the readiness line is the app's, placed by the app -------------------------
#
# Batch 369.1 pre-wrote the six-week readiness sentence and asked the brief to give it word
# for word after the call. In the fourth replay the brief put it inside the call (28 Oct) and
# repeated it when it was not due (1 Nov), so the app now places it itself.

#: One heading line; ``[ \t]`` rather than ``\s`` so a match never runs into the next line.
_HEADING_LINE = re.compile(r"^ {0,3}#{1,6}[ \t]+(?P<heading>[^\n]+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_YOUR_QUESTION = "your question"


def _readiness_line(context_packet: Mapping[str, Any]) -> tuple[str | None, bool]:
    """``(the app's readiness sentence, whether it is due today)``; no sentence, no line."""

    trend = _mapping(_mapping(context_packet.get("verdict")).get("readinessBaselineTrend"))
    sentence = trend.get("sentence")
    if not isinstance(sentence, str) or not sentence.strip():
        return None, False
    return " ".join(sentence.split()), trend.get("say") is True


def strip_readiness_line(context_packet: Mapping[str, Any], output_markdown: str) -> str:
    """``output_markdown`` less every copy of the app's readiness sentence the brief wrote.

    A copy is taken out with any bold around it, and a line it leaves holding nothing but
    a bullet or quote marker goes with it. A reworded version is not a copy and stays; the
    brief check finds one inside the call (``brief_check.MISS_READINESS_IN_CALL``).
    """

    sentence, _ = _readiness_line(context_packet)
    if sentence is None:
        return output_markdown
    copy = r"(?:\*\*|__)?" + r"\s+".join(re.escape(word) for word in sentence.split())
    copy += r"(?:\*\*|__)?"
    # A copy that is a whole line, bullet or quote first, then one inside other prose.
    text = re.sub(rf"^[ \t]*(?:[-*+>][ \t]+)*{copy}[ \t]*(?:\n|$)", "", output_markdown, flags=re.M)
    text = re.sub(copy, "", text)
    if text == output_markdown:
        return output_markdown
    text = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def place_readiness_line(context_packet: Mapping[str, Any], output_markdown: str) -> str:
    """The brief with the app's readiness sentence in its one place, on the mornings it is due.

    That place is the first line under the heading after Today's call, or after his
    question's answer when that has a heading of its own; with no such heading, the end of
    the brief. On a morning it is not due, the brief carries no copy of it at all.
    """

    sentence, due = _readiness_line(context_packet)
    text = strip_readiness_line(context_packet, output_markdown)
    if sentence is None or not due:
        return text
    call = _normalize_heading(TODAYS_CALL_HEADING)
    headings = [
        (match.start(), _normalize_heading(match.group("heading")))
        for match in _HEADING_LINE.finditer(text)
    ]
    call_at = next((i for i, (_, heading) in enumerate(headings) if heading.startswith(call)), None)
    target = (
        next(
            (
                start
                for start, heading in headings[call_at + 1 :]
                if not heading.startswith(_YOUR_QUESTION)
            ),
            None,
        )
        if call_at is not None
        else None
    )
    if target is None:
        return f"{text.rstrip()}\n\n{sentence}\n"
    line_end = text.find("\n", target)
    if line_end == -1:
        return f"{text.rstrip()}\n{sentence}\n"
    rest = text[line_end:].lstrip("\n")
    return f"{text[:line_end]}\n{sentence}\n\n{rest}"


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _non_empty_sequence(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes)) and bool(value)


def _normalize_heading(value: str) -> str:
    words = re.findall(r"[a-z0-9]+", value.casefold().replace("’", "'"))
    return " ".join(words)

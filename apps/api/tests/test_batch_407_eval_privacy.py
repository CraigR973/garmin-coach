"""Batch 407: the eval's committed recording holds no words or figures from his briefs.

The repo is public. On 24 Dec the recording would have carried one of his briefs' sentences,
with his own quoted words, because the eval copied the whole check result. The briefs stay
in the git-ignored scratchpad; the recording keeps which check fired, and on what. Every
word and figure here is invented.
"""

from __future__ import annotations

import json

from src.services.brief_eval import recordable

RESULT = {
    "passed": False,
    "misses": ["call_sentence", "range_claim", "unknown_figures"],
    "callWords": 88,
    "colourWords": ["amber"],
    "unknownFigures": ["61.5"],
    "statisticsWords": [],
    "engineWords": ["packet"],
    "missingOpenings": ["Because"],
    "internalWords": [],
    "incompleteCallSentence": 'Because you said "I feel grand today," the ride',
    "stageAgeLines": ["Deep sleep 1h 40m is above most men your age"],
    "stageTotals": ["7h 12m"],
    "checkinWords": ["Meh"],
    "rangeClaims": [{"sentence": "Your HRV is in range.", "measure": "HRV", "position": "below"}],
    "unnamedSwap": ["bring Friday forward"],
    "repair": {"attempted": True, "hrvUsualCorrected": [{"from": "47", "to": "53"}]},
}


def test_the_recording_keeps_no_sentence_or_figure_from_a_brief() -> None:
    kept = json.dumps(recordable(RESULT))
    for private in (
        "I feel grand",
        "61.5",
        "1h 40m",
        "7h 12m",
        "in range.",
        "Friday",
        "Meh",
        '"47"',
    ):
        assert private not in kept, private


def test_it_keeps_what_fired_and_on_what() -> None:
    kept = recordable(RESULT)
    assert kept["misses"] == RESULT["misses"]
    assert kept["passed"] is False
    assert kept["callWords"] == 88
    assert kept["missingOpenings"] == ["Because"]
    assert kept["incompleteCallSentence"] is True
    assert kept["unknownFigures"] == 1
    assert kept["rangeClaims"] == [{"measure": "HRV", "position": "below"}]
    assert kept["unnamedSwap"] is True
    assert kept["repair"] == {"attempted": True, "hrvUsualCorrected": 1}

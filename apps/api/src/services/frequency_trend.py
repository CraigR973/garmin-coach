"""A fortnight's rise or fall, held against the 12 weeks (Batches 417, 426 and 428).

The strength and walking cards each compare the last fortnight with the one before. After a
quiet fortnight two ordinary weeks read as "increasing", however far below his usual rate they
left him. Both cards, the handover and the strength read take the answer from here.

Pure: no database.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Final

#: Two weekly rates closer than this are the same rate.
_LEVEL_RATES: Final = 0.05


def rate_words(rate: float) -> str:
    """A weekly rate to one decimal, a half rounded up as the card's own figure is.

    Python rounds 2.25 to 2.2 and the browser to 2.3, so the card gave him both.
    """

    return str(Decimal(str(rate)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def against_twelve_weeks(
    trend: str, four: float, twelve: float, *, opening: str = "The"
) -> tuple[bool, str]:
    """Whether the twelve weeks go against a fortnight's rise or fall, and the comparison."""

    side = (
        "level with"
        if abs(four - twelve) <= twelve * _LEVEL_RATES
        else "above"
        if four > twelve
        else "below"
    )
    against = {"increasing": "below", "decreasing": "above"}.get(trend) == side
    return against, (
        f"{opening} 4-week rate ({rate_words(four)}/wk) is "
        f"{'still ' if against else ''}{side} the 12-week rate ({rate_words(twelve)}/wk)"
    )


def whole_trend(
    trend: str, reason: str, four: float, twelve: float, *, opening: str = "The"
) -> tuple[str, str]:
    """A rise or a fall over two fortnights, named as one only when the 12 weeks agree.

    Not for a card with nothing before its four weeks: the longer rate is then only the same
    sessions spread thin.
    """

    against, compared = against_twelve_weeks(trend, four, twelve, opening=opening)
    if not against:
        return trend, reason
    direction = "rise" if trend == "increasing" else "fall"
    return "mixed", f"{reason} {compared}, so this is not a {direction} overall."

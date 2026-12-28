"""Twenty-six invented nights around a band Garmin moved (Batch 338). Nobody's readings.

Garmin raised the floor of the HRV band by 1 ms for two days, then took it back. The
reading held, so the two mornings that went Red under the raised floor were the band's
doing; the crash two mornings later was real:

    morning              overnight  weekly  floor  ceiling
    FLOOR_RAISED             61       57      58      70    <- Red
    FLOOR_STILL_RAISED       58       57      58      70    <- Red
    CEILING_LOWERED          59       57      57      69
    CRASH                    48       56      57      69    <- genuine
    STILL_LOW                50       55      57      69    <- genuine

**The run is longer than it looks to need, and the reason is a bug Batch 271 shipped
once.** Its first series was shorter than the 14-day band reference window, so every unit
test exercised a truncated history while production exercised a full one, and the two
disagreed. A fixture must be at least as long as the longest window the code reads.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Final

FIRST_DAY: Final = date(2032, 10, 1)

_OVERNIGHT: Final = (
    *(61, 67, 64, 70, 66, 63, 69, 65, 71, 62, 68, 66, 72, 67),  # an ordinary fortnight
    *(66, 59, 55, 58, 54, 56, 55),  # a week drifting down
    *(61, 58, 59),  # holding, while the band moves
    *(48, 50),  # the crash
)
_FLOOR: Final = (*[56] * 14, *[57] * 7, *[58] * 2, *[57] * 3)
_CEILING: Final = (*[70] * 23, *[69] * 3)


def _weekly(index: int) -> int:
    nights = _OVERNIGHT[max(0, index - 6) : index + 1]
    return round(sum(nights) / len(nights))


#: (day, overnight, weekly, floor, ceiling)
SERIES: Final[tuple[tuple[date, int, int, int, int], ...]] = tuple(
    (FIRST_DAY + timedelta(days=index), overnight, _weekly(index), floor, ceiling)
    for index, (overnight, floor, ceiling) in enumerate(
        zip(_OVERNIGHT, _FLOOR, _CEILING, strict=True)
    )
)
(FLOOR_RAISED, FLOOR_STILL_RAISED, CEILING_LOWERED, CRASH, STILL_LOW) = (
    row[0] for row in SERIES[-5:]
)

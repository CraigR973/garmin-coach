"""Batch 289 — the coach sees the session the morning left.

The fixtures have the shape of eight days of stored morning reads and delivery records,
reduced to the fields the section is projected from; the days, sessions and figures are
invented. Asked from Home before lunch, the coach once called the morning's sweet spot
"unmodified"; the read had halved it, and that cut had been approved.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy.dialects import postgresql

from src.services.bulk_history_reads import select_morning_calls
from src.services.chat_context import _DROP_ORDER, _FETCHABLE_OMISSIONS, APP_STATE_CHAR_BUDGET
from src.services.coach_tools import TOOL_NAMES
from src.services.recent_mornings import (
    MORNING_CALL_ADJUSTED,
    MORNING_CALL_NO_BIKE,
    MORNING_CALL_UNCHANGED,
    ON_DEVICE_APPROVED,
    ON_DEVICE_NOT_OFFERED,
    ON_DEVICE_OFFERED_NOT_APPROVED,
    RECENT_MORNINGS_DAYS,
    DeliveryAudit,
    MorningCall,
    build_recent_mornings,
    load_recent_mornings,
)

HRV_REASON = "HRV is below baseline and marked low/unbalanced."
NOT_SKIPPED: dict[str, Any] = {
    "reason": None,
    "isRestDay": False,
    "holidayWindows": [],
    "insideHolidayWindow": False,
    "allPlannedWorkoutsSkipped": False,
}

SWEET_SPOT_ID = "6f1c2b8e-4d3a-4f57-8a10-2c9be7d05a31"
Z2_WED_ID = "b2a7e940-1c65-4b8d-9e3f-70d41f6c8b52"
EASY_Z2_SAT_ID = "0d94f3a6-7be2-4c18-b5d7-91ae3c60f473"
LONG_Z2_ID = "c5380d1b-e276-4a9f-8c04-3fb69a27de94"


def _workout(
    workout_id: str, title: str, workout_type: str, intensity: str, minutes: int, basis: str
) -> dict[str, Any]:
    return {
        "id": workout_id,
        "title": title,
        "workoutType": workout_type,
        "intensityTarget": intensity,
        "plannedDurationMin": minutes,
        "basis": basis,
        "status": "planned",
        # The stored rows also carry the structured workout; the section never reads it.
        "structuredWorkout": {"format": "bike", "steps": []},
    }


def _adjustment(
    workout_id: str, planned_min: int, adjusted_min: int, planned_pct: int, adjusted_pct: int
) -> dict[str, Any]:
    return {
        "source": "deterministic",
        "changed": True,
        "verdict": "Red",
        "removedHit": False,
        "plannedWorkoutId": workout_id,
        "plannedDurationMin": planned_min,
        "adjustedDurationMin": adjusted_min,
        "plannedWorkPowerPct": planned_pct,
        "adjustedWorkPowerPct": adjusted_pct,
        "classificationImpact": "none",
    }


def _morning(
    day: date,
    generated: datetime,
    verdict: str,
    reasons: list[str],
    workouts: list[dict[str, Any]],
    *,
    adjustment: dict[str, Any] | None = None,
    no_bike: bool = False,
) -> MorningCall:
    return MorningCall(
        subject_date=day,
        generated_at_utc=generated,
        verdict=verdict,
        reasons=reasons,
        verdict_adjustment=adjustment,
        requires_bike_rest=no_bike,
        rest_day=NOT_SKIPPED,
        planned_workouts=workouts,
    )


PLAN = "imported from your training plan"
MOVED = "moved to this day from the app's Today card"

MORNINGS = [
    _morning(
        date(2032, 6, 5),
        datetime(2032, 6, 5, 7, 52, 10),
        "Red",
        [HRV_REASON],
        [_workout(EASY_Z2_SAT_ID, "Easy Z2", "bike_endurance", "Zone 2 ~65–72% FTP", 80, MOVED)],
        adjustment=_adjustment(EASY_Z2_SAT_ID, 80, 56, 64, 64),
    ),
    _morning(
        date(2032, 6, 6),
        datetime(2032, 6, 6, 8, 5, 31),
        "Green",
        ["Sleep, measured HRV, and the current subjective signal clear the green rule."],
        [
            _workout(
                "7ea1504c-92f8-4d6b-a3e1-58c70b9df615",
                "Easy Z2",
                "bike_endurance",
                "Zone 2 ~65–72% FTP",
                50,
                MOVED,
            )
        ],
    ),
    _morning(
        date(2032, 6, 7),
        datetime(2032, 6, 7, 7, 44, 2),
        "Red",
        [
            HRV_REASON,
            "Overnight HRV sets an Amber ceiling: 41 ms is below the acute personal floor "
            "of 44.2 ms.",
        ],
        [],
        no_bike=True,
    ),
    _morning(
        date(2032, 6, 8),
        datetime(2032, 6, 8, 7, 58, 45),
        "Red",
        [
            HRV_REASON,
            "Overnight HRV sets an Amber ceiling: 43 ms is below the acute personal floor "
            "of 44.1 ms.",
        ],
        [
            _workout(
                "18c6df72-05ab-4e39-97f2-ad04e8b35c76",
                "Dumbbells (full-body)",
                "strength_maintenance",
                "Dumbbell circuit",
                25,
                MOVED,
            ),
            _workout(
                "93b05e2d-c41f-4a70-8d96-e6f2175a0b87",
                "VO₂ (4 × 3:00 @ 116%)",
                "bike_vo2",
                "116% FTP intervals",
                61,
                "edited in the app's interval editor",
            ),
        ],
        no_bike=True,
    ),
    _morning(
        date(2032, 6, 9),
        datetime(2032, 6, 9, 8, 20, 9),
        "Red",
        [HRV_REASON],
        [_workout(Z2_WED_ID, "Z2", "bike_endurance", "Zone 2 ~65–72% FTP", 70, PLAN)],
        adjustment=_adjustment(Z2_WED_ID, 70, 49, 66, 66),
    ),
    _morning(
        date(2032, 6, 10),
        datetime(2032, 6, 10, 7, 15, 40),
        "Red",
        [HRV_REASON],
        [
            _workout(
                SWEET_SPOT_ID,
                "Sweet Spot (2 × 25 min @ 90%)",
                "bike_sweet_spot",
                "Sweet Spot ~90% FTP",
                82,
                PLAN,
            )
        ],
        adjustment=_adjustment(SWEET_SPOT_ID, 82, 41, 100, 60),
    ),
    _morning(date(2032, 6, 11), datetime(2032, 6, 11, 9, 12, 54), "Red", [HRV_REASON], []),
    _morning(
        date(2032, 6, 12),
        datetime(2032, 6, 12, 7, 33, 18),
        "Red",
        [
            HRV_REASON,
            "Resting heart rate sets an Amber ceiling: it has been above the personal upper "
            "quartile of 49 bpm for two mornings.",
        ],
        [
            _workout(LONG_Z2_ID, "Long Z2", "bike_endurance", "Zone 2 ~65–72% FTP", 110, MOVED),
            _workout(
                "4ad7c810-63be-4f25-b19a-0c8d92e7f398",
                "Bodyweight",
                "strength_maintenance",
                "Bodyweight circuit",
                18,
                PLAN,
            ),
        ],
        no_bike=True,
    ),
]

AUDITS = [
    DeliveryAudit(
        date(2032, 6, 5),
        "workout_proposed",
        datetime(2032, 6, 5, 7, 52, 11),
        f"red-regen:{EASY_Z2_SAT_ID}:v2",
    ),
    DeliveryAudit(
        date(2032, 6, 9),
        "workout_proposed",
        datetime(2032, 6, 9, 8, 20, 10),
        f"red-regen:{Z2_WED_ID}:v1",
    ),
    DeliveryAudit(
        date(2032, 6, 9),
        "workout_pushed",
        datetime(2032, 6, 9, 8, 51, 36),
        f"approve:{Z2_WED_ID}:v1",
    ),
    DeliveryAudit(
        date(2032, 6, 10),
        "workout_proposed",
        datetime(2032, 6, 10, 7, 15, 41),
        f"red-regen:{SWEET_SPOT_ID}:v1",
    ),
    DeliveryAudit(
        date(2032, 6, 10),
        "workout_pushed",
        datetime(2032, 6, 10, 7, 38, 22),
        f"approve:{SWEET_SPOT_ID}:v1",
    ),
    DeliveryAudit(
        date(2032, 6, 12),
        "workout_proposed",
        datetime(2032, 6, 12, 7, 33, 19),
        f"red-regen:{LONG_Z2_ID}:v4",
    ),
]


def _days(today: date, mornings: list[MorningCall] = MORNINGS) -> dict[str, dict[str, Any]]:
    section = build_recent_mornings(today=today, mornings=mornings, audits=AUDITS)
    return {day["date"]: day for day in section["days"]}


def test_a_day_carries_the_cut_beside_the_plan_with_its_reason_and_his_approval() -> None:
    """The question asked before lunch: 41 minutes at 60% beside 82, and why (289.4)."""

    day = _days(date(2032, 6, 10))["2032-06-10"]

    assert day["morningRead"] is True
    assert day["verdict"] == "Red"
    assert day["reasons"] == [HRV_REASON]
    (session,) = day["sessions"]
    assert session["title"] == "Sweet Spot (2 × 25 min @ 90%)"
    assert session["planned"] == {
        "durationMin": 82,
        "intensity": "Sweet Spot ~90% FTP",
        "hardestIntervalPctFtp": 100,
    }
    assert session["morningCall"] == MORNING_CALL_ADJUSTED
    assert session["adjusted"] == {"durationMin": 41, "hardestIntervalPctFtp": 60}
    assert session["onHisDevice"] == ON_DEVICE_APPROVED
    assert session["approvedAtUtc"] == "2032-06-10T07:38:22Z"


def test_the_day_before_carries_its_own_cut() -> None:
    day = _days(date(2032, 6, 10))["2032-06-09"]

    (session,) = day["sessions"]
    assert session["morningCall"] == MORNING_CALL_ADJUSTED
    assert (session["planned"]["durationMin"], session["adjusted"]["durationMin"]) == (70, 49)
    assert session["adjusted"]["hardestIntervalPctFtp"] == 66
    assert session["onHisDevice"] == ON_DEVICE_APPROVED


def test_a_day_with_no_adjustment_shows_the_prescription_unchanged() -> None:
    day = _days(date(2032, 6, 10))["2032-06-06"]

    assert day["verdict"] == "Green"
    (session,) = day["sessions"]
    assert session["morningCall"] == MORNING_CALL_UNCHANGED
    assert session["planned"] == {"durationMin": 50, "intensity": "Zone 2 ~65–72% FTP"}
    assert "adjusted" not in session
    assert "onHisDevice" not in session


def test_a_cut_he_never_approved_says_the_planned_session_stayed() -> None:
    """5 Jun: 80 → 56 minutes offered and never approved."""

    day = _days(date(2032, 6, 11))["2032-06-05"]

    (session,) = day["sessions"]
    assert session["morningCall"] == MORNING_CALL_ADJUSTED
    assert session["onHisDevice"] == ON_DEVICE_OFFERED_NOT_APPROVED
    assert "approvedAtUtc" not in session


def test_a_cut_the_rail_never_offered_says_so() -> None:
    audits_without_offer = [a for a in AUDITS if a.subject_date != date(2032, 6, 10)]
    section = build_recent_mornings(
        today=date(2032, 6, 10), mornings=MORNINGS, audits=audits_without_offer
    )
    (session,) = section["days"][0]["sessions"]
    assert session["onHisDevice"] == ON_DEVICE_NOT_OFFERED


def test_an_approval_before_the_offer_is_not_an_approval_of_it() -> None:
    early = DeliveryAudit(
        date(2032, 6, 10),
        "workout_pushed",
        datetime(2032, 6, 10, 6, 0),
        f"approve:{SWEET_SPOT_ID}:v1",
    )
    offer = next(a for a in AUDITS if a.tag == f"red-regen:{SWEET_SPOT_ID}:v1")
    section = build_recent_mornings(
        today=date(2032, 6, 10), mornings=MORNINGS, audits=[early, offer]
    )
    (session,) = section["days"][0]["sessions"]
    assert session["onHisDevice"] == ON_DEVICE_OFFERED_NOT_APPROVED


def test_a_morning_that_ruled_out_riding_is_not_read_as_unchanged() -> None:
    """7, 8 and 12 Jun carry no adjustment because riding was ruled out."""

    days = _days(date(2032, 6, 12))
    vo2 = next(s for s in days["2032-06-08"]["sessions"] if s["workoutType"] == "bike_vo2")
    dumbbells = next(
        s for s in days["2032-06-08"]["sessions"] if s["workoutType"] == "strength_maintenance"
    )

    assert days["2032-06-08"]["noBikeAdvised"] is True
    assert vo2["morningCall"] == MORNING_CALL_NO_BIKE
    assert dumbbells["morningCall"] == MORNING_CALL_UNCHANGED
    assert days["2032-06-07"]["noBikeAdvised"] is True
    assert days["2032-06-07"]["sessions"] == []


def test_an_eased_ride_offered_on_a_no_bike_morning_is_named() -> None:
    """12 Jun: the brief says take the day off the bike; the rail still offered one."""

    day = _days(date(2032, 6, 12))["2032-06-12"]
    long_z2 = next(s for s in day["sessions"] if s["title"] == "Long Z2")

    assert long_z2["morningCall"] == MORNING_CALL_NO_BIKE
    assert long_z2["easedVersionOffered"] is True
    assert long_z2["onHisDevice"] == ON_DEVICE_OFFERED_NOT_APPROVED


def test_seven_days_newest_first_and_a_day_without_a_read_says_so() -> None:
    section = build_recent_mornings(today=date(2032, 6, 13), mornings=MORNINGS, audits=AUDITS)

    dates = [day["date"] for day in section["days"]]
    assert len(dates) == RECENT_MORNINGS_DAYS == 7
    assert dates[0] == "2032-06-13"
    assert dates[-1] == "2032-06-07"
    assert section["days"][0] == {"date": "2032-06-13", "morningRead": False}
    assert "Check here before telling Mark a session was unchanged" in section["meaning"]
    assert "never name a rule that is not listed" in section["meaning"]


def test_the_latest_read_of_a_day_is_the_one_that_counts() -> None:
    earlier = _morning(
        date(2032, 6, 10),
        datetime(2032, 6, 10, 6, 0),
        "Amber",
        ["An earlier reason."],
        MORNINGS[5].planned_workouts,
    )
    day = _days(date(2032, 6, 10), [earlier, *MORNINGS])["2032-06-10"]

    assert day["verdict"] == "Red"
    assert day["reasons"] == [HRV_REASON]


def test_a_full_week_fits_the_room_the_block_has() -> None:
    """Measured on production with the section present, untrimmed: 50,757 characters
    unanchored and 51,167 on a morning's brief; 55,502 replaying one question (an upper
    bound — it counts check-ins logged after it was asked).

    The ordinary blocks keep at least the 8,135 characters of headroom Batch 256
    sized for the unanchored block, and the busy day is not trimmed at all.
    """

    section = build_recent_mornings(today=date(2032, 6, 12), mornings=MORNINGS, audits=AUDITS)
    size = len(json.dumps(section, ensure_ascii=True, sort_keys=True, default=str))

    assert size < 5_000
    assert APP_STATE_CHAR_BUDGET - 51_167 >= 8_135
    assert APP_STATE_CHAR_BUDGET > 55_502


def test_the_section_is_dropped_late_and_can_be_fetched_back() -> None:
    assert _DROP_ORDER.index("recentMornings") > _DROP_ORDER.index("sleepHistory")
    assert _DROP_ORDER.index("recentMornings") < _DROP_ORDER.index("knowledgeBase")
    assert _FETCHABLE_OMISSIONS["recentMornings"] == "get_read"
    assert "get_read" in TOOL_NAMES


# --------------------------------------------------------------------------
# The wire: seven whole morning packets would be ~450 KB a question
# --------------------------------------------------------------------------


def _compiled(statement: Any) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


def test_the_projection_reads_each_packet_once_and_ships_none_of_it() -> None:
    sql = _compiled(select_morning_calls())

    assert sql.count("analyses.context_packet") == 1
    assert "JOIN LATERAL" in sql
    assert "OFFSET" in sql
    assert "analyses.context_packet," not in sql
    for label in (
        "reasons",
        "verdict_adjustment",
        "requires_bike_rest",
        "rest_day",
        "planned_workouts",
        "symptoms",
        "graded_easing",
    ):
        assert f"AS {label}" in sql, label
    assert "analyses.analysis_type" in sql


class _Rows:
    def all(self) -> list[Any]:
        return []


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> _Rows:
        self.statements.append(statement)
        return _Rows()


async def test_the_loader_never_selects_a_whole_packet() -> None:
    session = _RecordingSession()

    section = await load_recent_mornings(
        session,  # type: ignore[arg-type]
        uuid.uuid4(),
        today=date(2032, 6, 10),
        as_of_utc=datetime(2032, 6, 10, 10, 34, 7),
    )

    assert len(session.statements) == 2
    morning_sql, audit_sql = (_compiled(statement) for statement in session.statements)
    assert morning_sql.count("analyses.context_packet") == 1
    assert "JOIN LATERAL" in morning_sql
    assert "analyses.generated_at_utc <=" in morning_sql
    # The audit read takes one small key, never the record around it.
    assert "analyses.context_packet ->>" in audit_sql
    assert "analyses.context_packet," not in audit_sql
    assert "analyses.generated_at_utc <=" in audit_sql
    assert [day["morningRead"] for day in section["days"]] == [False] * 7

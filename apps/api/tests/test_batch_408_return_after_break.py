"""Batch 408: after a break, the plan picks up from what he last rode (the pure rules).

Every date, dose and session here is invented. The block is a 2121 block of nine weeks
starting Mon 2 Mar 2026: W1 W2 build, W3 recovery, W4 W5 build, W6 recovery, W7 W8 build,
W9 consolidation.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from src.services.return_after_break import (
    KIND_SWEET_SPOT,
    KIND_VO2,
    Dose,
    Session,
    Week,
    above,
    break_state,
    current_block,
    dose,
    floor_line,
    floor_repeats,
    return_offer,
)

START = date(2026, 3, 2)
TYPES = ["build", "build", "recovery", "build", "build", "recovery", "build", "build"]
TYPES.append("consolidation")


def _weeks(start: date = START) -> list[Week]:
    return [
        Week(
            start=start + timedelta(weeks=i),
            end=start + timedelta(weeks=i, days=6),
            block_type=kind,
            sequence_index=i + 1,
            name=f"W{i + 1:02d}",
        )
        for i, kind in enumerate(TYPES)
    ]


def _vo2(pct: int, reps: int, sets: int, on: int = 30, off: int = 30) -> dict[str, Any]:
    steps: list[dict[str, Any]] = [
        {"ramp": [55, 80], "label": "Warm-up", "minutes": 10},
        {"label": "Primer", "target": "100%", "pattern": "2 x 30s / 30s @55%"},
    ]
    for number in range(sets):
        steps.append(
            {
                "label": f"set {number}",
                "target": f"{pct}%",
                "pattern": f"{reps} x {on}s / {off}s @55%",
            }
        )
        steps.append({"label": "Recover", "target": "60%", "minutes": 4})
    steps.append({"ramp": [60, 40], "label": "Cool-down", "minutes": 10})
    return {"format": "bike", "steps": steps}


def _ss(pct: int, reps: int, minutes: int) -> dict[str, Any]:
    return {
        "format": "bike",
        "steps": [
            {"ramp": [55, 80], "label": "Warm-up", "minutes": 8},
            {"label": "Primer", "target": "100%", "pattern": "2 x 30s / 30s @55%"},
            {"label": "Warm-up", "target": "72%", "minutes": 3},
            {"label": "SS", "target": f"{pct}%", "pattern": f"{reps} x {minutes}min / 3min @60%"},
            {"ramp": [70, 45], "label": "Cool-down", "minutes": 10},
        ],
    }


def _z2() -> dict[str, Any]:
    return {
        "format": "bike",
        "steps": [
            {"ramp": [55, 80], "label": "Warm-up", "minutes": 10},
            {"label": "Z2", "target": "67%", "minutes": 35},
            {"ramp": [60, 40], "label": "Cool-down", "minutes": 10},
        ],
    }


def _session(
    sid: str,
    day: date,
    kind: str,
    structured: dict[str, Any],
    *,
    status: str = "planned",
    source: str = "block_generator_lock",
    title: str | None = None,
) -> Session:
    workout_type = {"vo2": "bike_vo2", "ss": "bike_sweet_spot", "z2": "bike_endurance"}[kind]
    return Session(
        id=sid,
        workout_date=day,
        workout_type=workout_type,
        status=status,
        title=title or f"{kind} {sid}",
        structured=structured,
        source=source,
    )


def _week_start(number: int) -> date:
    return START + timedelta(weeks=number - 1)


#: Each build week's key sessions: VO₂ on Tuesday, sweet spot on Thursday, stepping up.
DOSES: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {
    1: (_vo2(118, 10, 2), _ss(84, 2, 25)),
    2: (_vo2(118, 12, 2), _ss(84, 2, 30)),
    4: (_vo2(118, 10, 3), _ss(85, 2, 35)),
    5: (_vo2(118, 12, 3), _ss(85, 2, 40)),
    7: (_vo2(114, 10, 4, 30, 15), _ss(86, 2, 40)),
    8: (_vo2(116, 10, 4, 30, 15), _ss(87, 2, 40)),
}


def _block(done_weeks: set[int], *, extra: list[Session] | None = None) -> list[Session]:
    """The block's key sessions, completed in ``done_weeks`` (and a Z2 each Wednesday)."""

    sessions: list[Session] = []
    for week, (vo2, ss) in DOSES.items():
        status = "completed" if week in done_weeks else "planned"
        monday = _week_start(week)
        sessions.append(_session(f"v{week}", monday + timedelta(days=1), "vo2", vo2, status=status))
        sessions.append(_session(f"s{week}", monday + timedelta(days=3), "ss", ss, status=status))
        sessions.append(
            _session(f"z{week}", monday + timedelta(days=2), "z2", _z2(), status=status)
        )
    return sessions + (extra or [])


def _with_status(sessions: list[Session], sid: str, status: str) -> list[Session]:
    return [replace(s, status=status) if s.id == sid else s for s in sessions]


# -- dose ---------------------------------------------------------------------------------


def test_dose_reads_the_work_and_leaves_out_the_primer_and_warm_up() -> None:
    assert dose(_session("a", START, "vo2", _vo2(118, 10, 3))) == Dose(118.0, 900.0)
    assert dose(_session("a", START, "ss", _ss(85, 2, 35))) == Dose(85.0, 4200.0)
    assert dose(_session("a", START, "z2", _z2())) is None


def test_dose_reads_the_interval_editors_blocks() -> None:
    structured = {
        "format": "bike",
        "steps": [
            {"ramp": [55, 80], "label": "Warm-up", "minutes": 8},
            {
                "block": {
                    "rest": {"powerPct": 60, "durationSec": 180},
                    "work": {"powerPct": 82, "durationSec": 1500},
                    "repeat": 2,
                },
                "label": "2 × 25 min",
            },
            {"ramp": [70, 45], "label": "Cool-down", "minutes": 10},
        ],
    }
    assert dose(_session("a", START, "ss", structured)) == Dose(82.0, 3000.0)


def test_above_is_more_power_or_more_work_at_the_same_power() -> None:
    assert above(Dose(116, 1200), Dose(114, 1200))
    assert above(Dose(118, 1080), Dose(118, 900))
    assert not above(Dose(118, 900), Dose(118, 900))
    # Less power with more work is not above: the rule reads power first.
    assert not above(Dose(114, 1200), Dose(118, 900))
    assert not above(Dose(82, 3000), Dose(85, 4200))


# -- the block and the break ---------------------------------------------------------------


def test_the_current_block_starts_at_its_first_week() -> None:
    earlier = [
        Week(START - timedelta(weeks=2), START - timedelta(days=8), "build", 12),
        Week(START - timedelta(weeks=1), START - timedelta(days=1), "taper", 13),
    ]
    block = current_block([*earlier, *_weeks()], START + timedelta(days=20))
    assert [week.sequence_index for week in block] == list(range(1, 10))


def test_a_recovery_week_is_never_a_break() -> None:
    state = break_state(_weeks(), _block({1, 2}), _week_start(4) + timedelta(days=1))
    assert not state.active


def test_missed_build_weeks_after_the_last_completed_one_are_a_break() -> None:
    today = _week_start(7)
    state = break_state(_weeks(), _block({1, 2}), today)
    assert state.last_done is not None and state.last_done.name == "W02"
    assert [week.name for week in state.missed] == ["W04", "W05"]
    assert state.active


def test_a_build_week_still_running_is_not_missed() -> None:
    today = _week_start(5) + timedelta(days=4)
    state = break_state(_weeks(), _block({1, 2, 4}), today)
    assert not state.active


def test_one_key_session_completed_makes_a_week_done() -> None:
    sessions = _with_status(_block({1, 2}), "s4", "completed")
    state = break_state(_weeks(), sessions, _week_start(6))
    assert state.last_done is not None and state.last_done.name == "W04"
    assert [week.name for week in state.missed] == ["W05"]


# -- the floor -----------------------------------------------------------------------------


def test_after_a_break_a_harder_session_repeats_the_last_completed_one() -> None:
    today = _week_start(7) + timedelta(days=3)  # W7's sweet spot, Thursday
    repeats = floor_repeats(_weeks(), _block({1, 2, 4}), today)
    assert len(repeats) == 1
    repeat = repeats[0]
    assert repeat.session.id == "s7"
    assert repeat.repeat_of.id == "s4"
    assert repeat.missed_weeks == 1
    assert repeat.line == (
        "Today's sweet spot repeats your last one (26 Mar) instead of stepping up: you've "
        "missed one hard week."
    )


def test_the_floor_counts_every_missed_build_week() -> None:
    today = _week_start(7) + timedelta(days=3)
    repeats = floor_repeats(_weeks(), _block({1, 2}), today)
    assert [(r.session.id, r.repeat_of.id, r.missed_weeks) for r in repeats] == [("s7", "s2", 2)]
    assert repeats[0].line.endswith("you've missed two hard weeks.")


def test_a_session_no_harder_than_the_last_one_is_left_alone() -> None:
    # W7's VO₂ (4 × 10 30/15 at 114%) is lower power than W4's (3 × 10 30/30 at 118%).
    today = _week_start(7) + timedelta(days=1)
    assert floor_repeats(_weeks(), _block({1, 2, 4}), today) == []


def test_once_one_of_its_kind_is_completed_the_next_steps_up() -> None:
    sessions = _with_status(_block({1, 2, 4}), "s7", "completed")
    today = _week_start(8) + timedelta(days=3)
    assert floor_repeats(_weeks(), sessions, today) == []


def test_no_break_no_floor() -> None:
    today = _week_start(5) + timedelta(days=3)
    assert floor_repeats(_weeks(), _block({1, 2, 4}), today) == []


def test_the_floor_reads_only_planned_key_sessions_in_a_build_week() -> None:
    today = _week_start(7) + timedelta(days=3)
    skipped = _with_status(_block({1, 2, 4}), "s7", "skipped")
    assert floor_repeats(_weeks(), skipped, today) == []
    # A recovery week's light sessions are not key work, and no floor runs in one.
    assert floor_repeats(_weeks(), _block({1, 2}), _week_start(6) + timedelta(days=1)) == []


def test_a_repeat_only_takes_away() -> None:
    """Batch 412 (Decision #539): a repeat is sent only where it fits inside today's session
    in both work power and time at work. Today's sweet spot here is sharper but shorter than
    his last one (2 × 12 min at 86% after 2 × 35 min at 85%): it is above his last one, yet
    the repeat would lengthen it, so the plan's session stands."""

    sharper = _ss(86, 2, 12)
    sessions = [replace(s, structured=sharper) if s.id == "s7" else s for s in _block({1, 2, 4})]
    today = _week_start(7) + timedelta(days=3)
    planned = dose(next(s for s in sessions if s.id == "s7"))
    last = dose(next(s for s in sessions if s.id == "s4"))
    assert planned is not None and last is not None
    assert above(planned, last)
    assert last.work_seconds > planned.work_seconds
    assert floor_repeats(_weeks(), sessions, today) == []


def test_a_repeat_that_fits_inside_is_still_sent() -> None:
    # The same power as his last one with more work, or more of both: the repeat fits inside.
    for longer in (_ss(85, 2, 40), _ss(86, 2, 40)):
        sessions = [replace(s, structured=longer) if s.id == "s7" else s for s in _block({1, 2, 4})]
        today = _week_start(7) + timedelta(days=3)
        assert [r.repeat_of.id for r in floor_repeats(_weeks(), sessions, today)] == ["s4"]


def test_floor_line_words() -> None:
    assert floor_line(KIND_VO2, date(2026, 3, 10), 3) == (
        "Today's VO₂ repeats your last one (10 Mar) instead of stepping up: you've missed "
        "three hard weeks."
    )
    assert floor_line(KIND_SWEET_SPOT, date(2026, 3, 1), 1).endswith("one hard week.")


# -- the offer -----------------------------------------------------------------------------


def test_the_offer_repeats_the_last_week_then_the_missed_weeks_in_order() -> None:
    offer = return_offer(_weeks(), _block({1, 2}), _week_start(7))
    assert offer is not None
    assert offer.last_done.name == "W02"
    assert [week.name for week in offer.missed] == ["W04", "W05"]
    pairs = [(c.target.id, c.source.id if c.source else None) for c in offer.changes]
    # W7 repeats W2; W8 takes W4's sessions. W5's, W7's and W8's own steps are dropped.
    assert pairs == [("v7", "v2"), ("s7", "s2"), ("v8", "v4"), ("s8", "s4")]
    assert offer.week_label == "9 Mar"
    assert offer.body.startswith("Your last hard week was the week of 9 Mar. I'd repeat")
    assert "then carry on from the weeks you missed" in offer.body
    assert offer.done_line == "Done. Your hard sessions now pick up from the week of 9 Mar."


def test_the_offer_is_shown_in_the_recovery_week_before_the_build_resumes() -> None:
    offer = return_offer(_weeks(), _block({1, 2, 4}), _week_start(6) + timedelta(days=2))
    assert offer is not None
    assert [(c.target.id, c.source.id if c.source else None) for c in offer.changes] == [
        ("v7", "v4"),
        ("s7", "s4"),
        ("v8", "v5"),
        ("s8", "s5"),
    ]


def test_the_offer_keeps_a_session_he_edited() -> None:
    edited = _session(
        "s7e",
        _week_start(7) + timedelta(days=3),
        "ss",
        _ss(82, 2, 25),
        source="interval_editor",
        title="Sweet Spot (2 × 25 min/3 min @ 82%/60%)",
    )
    sessions = [s for s in _block({1, 2, 4}) if s.id != "s7"] + [edited]
    offer = return_offer(_weeks(), sessions, _week_start(6) + timedelta(days=2))
    assert offer is not None
    kept = [c for c in offer.changes if c.kept]
    assert [c.target.id for c in kept] == ["s7e"]
    assert kept[0].line == "Thu 16 Apr: kept as you set it"


def test_a_changed_line_says_as_on_only_for_a_session_he_rode() -> None:
    offer = return_offer(_weeks(), _block({1, 2, 4}), _week_start(6) + timedelta(days=2))
    assert offer is not None
    by_target = {c.target.id: c for c in offer.changes}
    assert by_target["v7"].line == "Tue 14 Apr: vo2 v7 → vo2 v4 (as on 24 Mar)"
    # W5 was missed: its session was never ridden, so no "as on".
    assert by_target["v8"].line == "Tue 21 Apr: vo2 v8 → vo2 v5"


def test_one_build_week_left_says_only_the_repeat() -> None:
    today = _week_start(8)
    offer = return_offer(_weeks(), _block({1, 2, 4}), today)
    assert offer is not None
    assert [week.name for week in offer.target_weeks] == ["W08"]
    assert offer.body == (
        "Your last hard week was the week of 23 Mar. I'd repeat that week's hard sessions "
        "next. Your easy rides, strength and the end of your plan stay as they are."
    )


def test_no_offer_without_a_break_or_with_no_build_week_left() -> None:
    assert return_offer(_weeks(), _block({1, 2, 4, 5}), _week_start(6)) is None
    assert return_offer(_weeks(), _block({1, 2}), _week_start(9)) is None


def test_the_fingerprint_names_every_change() -> None:
    offer = return_offer(_weeks(), _block({1, 2, 4}), _week_start(6))
    assert offer is not None
    assert offer.fingerprint == "v7>v4|s7>s4|v8>v5|s8>s5"

"""Batch 409: after a break, each hard session steps up from what he rode (the pure rule).

Craig's option (a), 24 Dec 2026: after a break, each hard session of a kind is capped at the
next step of the block's progression above what he last rode of that kind, until a session
reaches the plan's own dose for its week; one step per completed session.

Every date, dose and session here is invented, well away from any real plan. The block is
twelve weeks from Mon 2 Feb 2026: W1 W2 build, W3 recovery, W4 W5 build, W6 recovery,
W7 W8 W9 build, W10 consolidation, W11 taper, W12 recovery.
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
    dose,
    floor_repeats,
    ridden_dose,
    step_caps,
    step_line,
)
from src.services.workout_delivery import expand_structured_steps

START = date(2026, 2, 2)
TYPES = ["build", "build", "recovery", "build", "build", "recovery", "build", "build", "build"]
TYPES += ["consolidation", "taper", "recovery"]


def _weeks() -> list[Week]:
    return [
        Week(
            start=START + timedelta(weeks=i),
            end=START + timedelta(weeks=i, days=6),
            block_type=kind,
            sequence_index=i + 1,
            name=f"W{i + 1:02d}",
        )
        for i, kind in enumerate(TYPES)
    ]


def _monday(week: int) -> date:
    return START + timedelta(weeks=week - 1)


def _wed(week: int) -> date:
    return _monday(week) + timedelta(days=2)


def _fri(week: int) -> date:
    return _monday(week) + timedelta(days=4)


def _vo2(pct: int, reps: int, sets: int) -> dict[str, Any]:
    steps: list[dict[str, Any]] = [
        {"ramp": [50, 75], "label": "Warm-up", "minutes": 12},
        {"label": "Primer", "target": "100%", "pattern": "2 x 30s / 30s @55%"},
    ]
    for number in range(sets):
        steps.append(
            {"label": f"set {number}", "target": f"{pct}%", "pattern": f"{reps} x 20s / 40s @50%"}
        )
        steps.append({"label": "Recover", "target": "58%", "minutes": 5})
    steps.append({"ramp": [58, 42], "label": "Cool-down", "minutes": 8})
    return {"format": "bike", "steps": steps}


def _ss(pct: int, reps: int, minutes: int) -> dict[str, Any]:
    return {
        "format": "bike",
        "steps": [
            {"ramp": [50, 75], "label": "Warm-up", "minutes": 9},
            {"label": "SS", "target": f"{pct}%", "pattern": f"{reps} x {minutes}min / 4min @58%"},
            {"ramp": [65, 45], "label": "Cool-down", "minutes": 9},
        ],
    }


#: The plan's own key sessions, by week: VO₂ on Wednesday, sweet spot on Friday.
PLAN: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {
    1: (_vo2(140, 7, 2), _ss(81, 3, 11)),
    2: (_vo2(140, 9, 2), _ss(81, 3, 13)),
    3: (_vo2(140, 5, 1), _ss(81, 2, 9)),  # recovery
    4: (_vo2(142, 9, 2), _ss(82, 3, 13)),
    5: (_vo2(142, 9, 3), _ss(82, 4, 13)),
    6: (_vo2(140, 5, 1), _ss(81, 2, 9)),  # recovery
    7: (_vo2(144, 9, 3), _ss(83, 4, 13)),
    8: (_vo2(146, 9, 3), _ss(83, 4, 15)),
    9: (_vo2(146, 11, 3), _ss(83, 4, 17)),
    10: (_vo2(146, 11, 3), _ss(83, 4, 17)),  # consolidation, at the peak
    11: (_vo2(140, 5, 1), _ss(81, 2, 9)),  # taper
    12: (_vo2(140, 5, 1), _ss(81, 2, 9)),  # recovery
}


def _session(
    sid: str,
    day: date,
    kind: str,
    structured: dict[str, Any],
    *,
    status: str = "planned",
    source: str = "block_generator_lock",
) -> Session:
    return Session(
        id=sid,
        workout_date=day,
        workout_type={"vo2": "bike_vo2", "ss": "bike_sweet_spot"}[kind],
        status=status,
        title=f"{kind} {sid}",
        structured=structured,
        source=source,
    )


def _rows(prefix: str, status_of: dict[int, str] | None = None) -> list[Session]:
    rows: list[Session] = []
    for week, (vo2, ss) in PLAN.items():
        status = (status_of or {}).get(week, "planned")
        rows.append(_session(f"{prefix}v{week}", _wed(week), "vo2", vo2, status=status))
        rows.append(_session(f"{prefix}s{week}", _fri(week), "ss", ss, status=status))
    return rows


def _plan() -> list[Session]:
    """The plan's own rows (``block_generator_lock``), as the block was written."""

    return _rows("p")


def _active(done: set[int], *, skipped: set[int] | None = None) -> list[Session]:
    """The active rows: the plan's own, completed in ``done`` and skipped in ``skipped``."""

    status_of = {week: "completed" for week in done}
    status_of.update({week: "skipped" for week in skipped or set()})
    return _rows("", status_of)


def _set(rows: list[Session], sid: str, **changes: Any) -> list[Session]:
    return [replace(row, **changes) if row.id == sid else row for row in rows]


def _dose(structured: dict[str, Any], kind: str = "vo2") -> Dose:
    found = dose(_session("x", START, kind, structured))
    assert found is not None
    return found


def _ir(structured: dict[str, Any], origin: str | None = None, **adjustment: Any) -> dict[str, Any]:
    ir: dict[str, Any] = {"steps": expand_structured_steps(structured, None)}
    if origin is not None:
        ir["origin"] = origin
    if adjustment:
        ir["adjustment"] = adjustment
    return ir


# W4 and W5 missed after W2 (a break); W7 his first sessions back, ridden as the floor's
# repeat of W2's (``ridden``); today W8.
BACK = _active({1, 2, 7}, skipped={4, 5})
RODE_W2 = {"v7": _dose(PLAN[2][0]), "s7": _dose(PLAN[2][1], "ss")}


# -- the gap Batch 408 left ----------------------------------------------------------------


def test_after_the_first_session_back_the_next_is_capped_one_step_up() -> None:
    # 408's floor is over: his first VO₂ back is done, so no missed week lies after it.
    assert floor_repeats(_weeks(), BACK, _wed(8)) == []
    caps = step_caps(_weeks(), BACK, _plan(), _wed(8), RODE_W2)
    assert [(cap.session.id, cap.step.id, cap.last.id) for cap in caps] == [("v8", "pv4", "v7")]
    # The next step of the block's progression above what he rode (W2's), not W8's.
    assert dose(caps[0].step) == _dose(PLAN[4][0])
    assert caps[0].line == (
        "Today's VO₂ is one step up from your last one (18 Mar), not the plan's: you're still "
        "working back."
    )


def test_the_cap_reads_what_he_rode_not_the_completed_row() -> None:
    # The row says W7's VO₂, but the floor sent W2's: the step is from W2's.
    caps = step_caps(_weeks(), BACK, _plan(), _fri(8), RODE_W2)
    assert [(cap.session.id, cap.step.id) for cap in caps] == [("s8", "ps4")]
    # With nothing delivered to read, the completed row is what he rode: W7's own, so he
    # is back on the plan and nothing is capped.
    assert step_caps(_weeks(), BACK, _plan(), _fri(8), {}) == []


def test_one_step_per_completed_session() -> None:
    # He rode W8's capped step (W4's VO₂); W9's is capped at the step after it (W5's).
    rows = _set(BACK, "v8", status="completed")
    rode = {**RODE_W2, "v8": _dose(PLAN[4][0])}
    caps = step_caps(_weeks(), rows, _plan(), _wed(9), rode)
    assert [(cap.session.id, cap.step.id, cap.last.id) for cap in caps] == [("v9", "pv5", "v8")]


def test_the_return_ends_once_a_session_reaches_the_plans_dose_for_its_week() -> None:
    # He rode W8's VO₂ as the plan wrote it: he is back on the plan.
    rows = _set(BACK, "v8", status="completed")
    rode = {**RODE_W2, "v8": _dose(PLAN[8][0])}
    assert step_caps(_weeks(), rows, _plan(), _wed(9), rode) == []


def test_once_back_on_the_plan_a_harder_session_later_is_not_capped() -> None:
    # He rode W8's VO₂ as the plan wrote it, so he is back; W9's, moved here from a harder
    # week, is the plan's to give, two steps above what he rode.
    rows = _set(_set(BACK, "v8", status="completed"), "v9", structured=_vo2(150, 13, 3))
    rode = {**RODE_W2, "v8": _dose(PLAN[8][0])}
    assert step_caps(_weeks(), rows, _plan(), _wed(9), rode) == []
    # Still working back (W8 ridden at W4's step), the same session would be capped.
    rode = {**RODE_W2, "v8": _dose(PLAN[4][0])}
    caps = step_caps(_weeks(), rows, _plan(), _wed(9), rode)
    assert [(cap.session.id, cap.step.id) for cap in caps] == [("v9", "pv5")]


def test_a_second_break_during_a_return_is_the_floors() -> None:
    # A break (W4), a session back ridden low (W5), then W7 missed too: the break is open
    # again, so W8 repeats his last one and is not capped.
    rows = _active({1, 2, 5}, skipped={4, 7})
    rode = {"v5": _dose(PLAN[2][0])}
    assert [r.session.id for r in floor_repeats(_weeks(), rows, _wed(8))] == ["v8"]
    assert step_caps(_weeks(), rows, _plan(), _wed(8), rode) == []


def test_the_kinds_return_apart() -> None:
    # The sweet spot is back on the plan; the VO₂ is still working back.
    rode = {"v7": _dose(PLAN[2][0]), "s7": _dose(PLAN[7][1], "ss")}
    caps = step_caps(_weeks(), BACK, _plan(), _wed(8), rode)
    assert [cap.kind for cap in caps] == [KIND_VO2]
    assert step_caps(_weeks(), BACK, _plan(), _fri(8), rode) == []


def test_the_cap_never_raises_a_session() -> None:
    # Today's session is no harder than what he rode (a copy of it, by Craig): left alone.
    rows = _set(BACK, "v8", structured=PLAN[2][0], source="block_generator_lock")
    assert step_caps(_weeks(), rows, _plan(), _wed(8), RODE_W2) == []
    # Today's session already is the step: nothing to cap, and no line saying otherwise.
    rows = _set(BACK, "v8", structured=PLAN[4][0], source="block_generator_lock")
    assert step_caps(_weeks(), rows, _plan(), _wed(8), RODE_W2) == []


def test_a_session_edited_by_hand_is_kept() -> None:
    for source in ("interval_editor", "operator_edit"):
        rows = _set(BACK, "v8", source=source)
        assert step_caps(_weeks(), rows, _plan(), _wed(8), RODE_W2) == []


def test_no_break_no_cap() -> None:
    rows = _active({1, 2, 4, 5, 7})
    rode = {"v7": _dose(PLAN[2][0])}  # even a session ridden low, with no break behind it
    assert step_caps(_weeks(), rows, _plan(), _wed(8), rode) == []


def test_while_the_break_is_open_the_floor_acts_not_the_cap() -> None:
    rows = _active({1, 2}, skipped={4, 5})
    assert [r.session.id for r in floor_repeats(_weeks(), rows, _wed(7))] == ["v7"]
    assert step_caps(_weeks(), rows, _plan(), _wed(7), {}) == []


def test_a_recovery_week_is_neither_a_step_nor_a_cap() -> None:
    # A light recovery session ridden after the break is not his last one.
    rows = _active({1, 2, 6, 7}, skipped={4, 5})
    caps = step_caps(_weeks(), rows, _plan(), _wed(8), RODE_W2)
    assert [(cap.session.id, cap.last.id) for cap in caps] == [("v8", "v7")]
    # And no session in a recovery week is capped, even one heavier than the step.
    rows = _set(_active({1, 2, 7, 8, 9}, skipped={4, 5}), "v12", structured=PLAN[9][0])
    rode = {"v7": _dose(PLAN[2][0]), "v8": _dose(PLAN[4][0]), "v9": _dose(PLAN[5][0])}
    assert step_caps(_weeks(), rows, _plan(), _wed(12), rode) == []


def test_a_consolidation_week_after_a_return_is_capped_too() -> None:
    rows = _active({1, 2, 7, 8, 9}, skipped={4, 5})
    rode = {"v7": _dose(PLAN[2][0]), "v8": _dose(PLAN[4][0]), "v9": _dose(PLAN[5][0])}
    caps = step_caps(_weeks(), rows, _plan(), _wed(10), rode)
    assert [(cap.session.id, cap.step.id, cap.last.id) for cap in caps] == [("v10", "pv7", "v9")]


def test_a_short_sharp_session_is_never_lengthened_to_the_step() -> None:
    # W10's VO₂ written short and sharp: above what he rode by power, with far less work
    # than the step. Sending the step would add work, so the plan's session stands.
    short = _vo2(150, 5, 1)
    rows = _set(_active({1, 2, 7, 8, 9}, skipped={4, 5}), "v10", structured=short)
    rode = {"v7": _dose(PLAN[2][0]), "v8": _dose(PLAN[4][0]), "v9": _dose(PLAN[5][0])}
    step = _dose(PLAN[7][0])
    assert above(_dose(short), rode["v9"]) and above(_dose(short), step)
    assert _dose(short).work_seconds < step.work_seconds
    assert step_caps(_weeks(), rows, _plan(), _wed(10), rode) == []


def test_only_planned_key_sessions_today_are_capped() -> None:
    rows = _set(BACK, "v8", status="skipped")
    assert step_caps(_weeks(), rows, _plan(), _wed(8), RODE_W2) == []
    assert step_caps(_weeks(), BACK, _plan(), _monday(8), RODE_W2) == []


def test_step_line_words() -> None:
    assert step_line(KIND_VO2, date(2026, 3, 9)) == (
        "Today's VO₂ is one step up from your last one (9 Mar), not the plan's: you're still "
        "working back."
    )
    assert step_line(KIND_SWEET_SPOT, date(2026, 3, 1)).startswith("Today's sweet spot is one")


def test_the_packet_names_the_step_and_his_last_one() -> None:
    (cap,) = step_caps(_weeks(), BACK, _plan(), _wed(8), RODE_W2)
    assert cap.to_packet() == {
        "plannedWorkoutId": "v8",
        "kind": KIND_VO2,
        "sessionTitle": "vo2 v8",
        "stepOfId": "pv4",
        "stepOfDate": _wed(4).isoformat(),
        "stepOfTitle": "vo2 pv4",
        "lastId": "v7",
        "lastDate": _wed(7).isoformat(),
        "lastTitle": "vo2 v7",
        "line": cap.line,
    }


# -- what he rode -------------------------------------------------------------------------


def test_what_he_rode_is_the_delivered_ride() -> None:
    row = _session("r", _wed(7), "vo2", PLAN[7][0], status="completed")
    assert ridden_dose(row, None, {}) == _dose(PLAN[7][0])  # nothing delivered: the row
    assert ridden_dose(row, _ir(PLAN[2][0]), {}) == _dose(PLAN[2][0])
    for origin in ("interval_editor", "return_floor", "return_step"):
        assert ridden_dose(row, _ir(PLAN[4][0], origin), {}) == _dose(PLAN[4][0])


def test_an_eased_day_is_not_a_step_back() -> None:
    row = _session("r", _wed(7), "vo2", PLAN[7][0], status="completed")
    eased = _ir(_vo2(104, 9, 3), "graded_amber_ease", changed=True)
    assert ridden_dose(row, eased, {}) == _dose(PLAN[7][0])
    for origin in ("amber_regeneration", "red_substitution", "graded_tired_zone2"):
        assert ridden_dose(row, _ir(_vo2(60, 1, 1), origin), {}) == _dose(PLAN[7][0])
    # An eased repeat, or an eased step: what he rode is the session it carried.
    source = _session("src", _wed(2), "vo2", PLAN[2][0], status="completed")
    repeat = _ir(_vo2(104, 9, 2), "graded_amber_ease", repeatOf={"plannedWorkoutId": "src"})
    assert ridden_dose(row, repeat, {"src": source}) == _dose(PLAN[2][0])
    step = _ir(_vo2(104, 9, 2), "graded_amber_ease", stepOf={"plannedWorkoutId": "src"})
    assert ridden_dose(row, step, {"src": source}) == _dose(PLAN[2][0])

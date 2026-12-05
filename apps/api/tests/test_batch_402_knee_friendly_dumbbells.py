"""Batch 402 — knee-friendly dumbbell sessions (Decision #524).

On 24 Nov 2026 two dumbbell moves were reported as hard on his knees: Dumbbells A's reverse
lunge and Dumbbells B's step-up. The coach suggested alternatives and passed nothing on, and
every upcoming session kept both. Craig chose a glute bridge (A) and a goblet squat (B).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Activity, Analysis, PlannedWorkout
from src.models.profile import Profile, UserRole
from src.services.coach_policy import INTERNAL_SOURCE_BASIS
from src.services.garmin_strength_export import MOVES_A, MOVES_B, build_garmin_strength_workout
from src.services.next_plan import (
    _STRENGTH_A_MOVES,
    _STRENGTH_B_MOVES,
    HARDER_VERSIONS,
    WEEKS,
    strength,
)
from src.services.strength_watch import (
    AUDIT_TYPE,
    STATUS_PLACED,
    STATUS_REMOVED,
    StrengthWatchService,
    watch_name_for,
)
from src.services.workout_match import SIGNATURE_A, strength_material_difference
from src.tools.dumbbell_swap import (
    AUDIT_TYPE_EDITED,
    OPERATOR_EDIT_SOURCE,
    checked_reason,
    names_a_swapped_move,
    run,
    swap_sessions,
    swapped,
)
from tests.test_batch_368_strength_as_done import _FakeWatch

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-05-batch-402-wording.md"
A_TITLE = "Dumbbells A (legs and back)"
B_TITLE = "Dumbbells B (upper body)"
OLD_A = (
    "Goblet squat, Romanian deadlift, reverse lunge (each leg), one-arm row (each arm), calf "
    "raise, side plank (30 s each side), low hops (2 × 10, soft landings). 4 × 8 on the first "
    "three moves, 3 × 8 on the rest, 2 reps in reserve."
)
OLD_B = (
    "Shoulder press, reverse-grip row, floor press, pullover, curl, triceps extension, "
    "step-up (each leg), dead bug. 3 × 8, 2 reps in reserve."
)
REASON = "Mark said the reverse lunge and step-up were hard on his knees (24 Nov)."


def _structured(summary: str) -> dict[str, Any]:
    moves = summary.split(". ")[0]
    return {
        "steps": [{"label": f"Dumbbell sets: {moves.lower()}", "target": "3 × 8", "minutes": 25}],
        "format": "strength",
        "summary": summary,
    }


# -- the moves, in the next plan and on the watch -----------------------------------------


@pytest.mark.parametrize("week_index", range(len(WEEKS)))
def test_no_week_of_the_next_plan_asks_for_either_move(week_index: int) -> None:
    for session in ("A", "B"):
        built = strength(WEEKS[week_index].strength, session=session).structured_workout
        text = json.dumps(built).lower()
        assert "lunge" not in text and "step-up" not in text, (session, week_index)
    a = json.dumps(strength(WEEKS[week_index].strength, session="A").structured_workout)
    b = json.dumps(strength(WEEKS[week_index].strength, session="B").structured_workout)
    assert "glute bridge" in a.lower() and "goblet squat" in b.lower()


def test_as_harder_version_line_no_longer_names_a_lunge() -> None:
    assert "lunge" not in HARDER_VERSIONS
    assert HARDER_VERSIONS == "the harder version of each move you can (one leg on the deadlift)"


def test_the_watch_sends_the_new_moves_and_no_lunge() -> None:
    a = {move.label: move for move in MOVES_A}
    b = {move.label: move for move in MOVES_B}
    assert a["Glute bridge"].category == "HIP_RAISE"
    assert b["Goblet squat"].category == "SQUAT" and b["Goblet squat"].exercise_name == (
        "GOBLET_SQUAT"
    )
    assert all(move.category != "LUNGE" for move in (*MOVES_A, *MOVES_B))
    assert len(MOVES_A) == 7 and len(MOVES_B) == 8
    payload = build_garmin_strength_workout(
        name="Dumbbells A · Thu 10 Dec", moves=MOVES_A, intensity_target="Dumbbells 3 × 8"
    )
    assert "Glute bridge" in json.dumps(payload) and "Reverse lunge" not in json.dumps(payload)


def test_a_is_still_known_by_its_deadlift_and_a_circuit_with_bridges_never_completes_it() -> None:
    """His bodyweight circuits include glute bridges, so the bridge is not A's signature."""

    assert SIGNATURE_A == frozenset({"DEADLIFT", "LUNGE"})
    a = PlannedWorkout(
        id=uuid.uuid4(),
        title=A_TITLE,
        workout_type="strength_maintenance",
        intensity_target="Dumbbells 3 × 8",
        structured_workout={"summary": "", "steps": []},
        status="planned",
    )

    def done(categories: list[str]) -> Activity:
        sets = [{"category": item} for item in categories]
        return Activity(
            id=uuid.uuid4(),
            activity_name="Strength",
            raw_summary={"summarizedExerciseSets": sets},
        )

    circuit = ["HIP_RAISE", "PUSH_UP", "PLANK", "CORE", "SQUAT"]
    assert strength_material_difference(a, done(circuit)) is not None
    new_a = ["SQUAT", "DEADLIFT", "HIP_RAISE", "ROW", "CALF_RAISE", "PLANK"]
    assert strength_material_difference(a, done(new_a)) is None


def test_the_coach_can_say_who_changed_a_session() -> None:
    assert INTERNAL_SOURCE_BASIS[OPERATOR_EDIT_SOURCE] == "changed by Craig, not by you"


# -- the swap ---------------------------------------------------------------------------------


def test_the_swap_renames_only_the_two_moves_wherever_they_are_written() -> None:
    old = _structured(OLD_A)
    new = swapped(old)
    assert "glute bridge" in new["summary"] and "glute bridge" in new["steps"][0]["label"]
    assert "reverse lunge" not in json.dumps(new)
    assert new["steps"][0]["target"] == old["steps"][0]["target"]
    assert re.sub("glute bridge", "reverse lunge (each leg)", json.dumps(new)) == json.dumps(old)
    assert names_a_swapped_move(old) and not names_a_swapped_move(new)
    assert "goblet squat, dead bug" in swapped(_structured(OLD_B))["summary"]
    assert not names_a_swapped_move({"summary": "Z2 ride", "steps": []})


@pytest.mark.parametrize("reason", ["", "   ", "x" * 281])
def test_a_reason_is_required_and_short(reason: str) -> None:
    with pytest.raises(SystemExit):
        checked_reason(reason)


async def _seed(session: AsyncSession, today: date) -> tuple[Profile, dict[str, PlannedWorkout]]:
    player = Profile(
        id=uuid.uuid4(), display_name=f"Knees {uuid.uuid4().hex[:6]}",
        role=UserRole.admin, timezone="Europe/London", is_active=True,
    )  # fmt: skip
    session.add(player)
    await session.flush()

    def row(day: date, title: str, summary: str, **extra: Any) -> PlannedWorkout:
        fields: dict[str, Any] = {
            "user_id": player.id, "workout_date": day, "version": 2, "title": title,
            "workout_type": "strength_maintenance", "status": "planned", "is_active": True,
            "planned_duration_min": 25, "intensity_target": "Dumbbells 3 × 8",
            "structured_workout": _structured(summary), "source": "block_generator_lock",
        }  # fmt: skip
        fields.update(extra)
        return PlannedWorkout(**fields)

    rows = {
        "b_today": row(today, B_TITLE, OLD_B),
        "a_next": row(today + timedelta(days=5), A_TITLE, OLD_A, source="operator_move"),
        "a_done": row(today + timedelta(days=1), A_TITLE, OLD_A, status="completed"),
        "a_past": row(today - timedelta(days=2), A_TITLE, OLD_A),
        "ride": row(
            today + timedelta(days=2),
            "Z2 + Neuromuscular",
            "Steady ride.",
            workout_type="endurance",
        ),  # fmt: skip
    }
    session.add_all(rows.values())
    await session.commit()
    return player, rows


@pytest.mark.asyncio
async def test_on_postgres_each_upcoming_session_becomes_a_new_version_with_its_reason(
    db_conn: AsyncConnection,
) -> None:
    today = date(2026, 12, 5)
    async with AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    ) as session:
        player, rows = await _seed(session, today)
        # A dry run rolls back, which expires every loaded row: keep the ids first.
        player_id = player.id
        ids = {key: row.id for key, row in rows.items()}
        base = ["--reason", REASON, "--profile-id", str(player_id)]

        dry_code, dry = await run(session, base, today=today)
        assert (dry_code, dry["committed"], dry["rows"]) == (0, False, 2)
        refused, why = await run(session, [*base, "--commit"], today=today)
        assert refused == 2
        assert why["refused"] == "pass --expect with the number of rows the dry run found"
        wrong, why = await run(session, [*base, "--commit", "--expect", "3"], today=today)
        assert wrong == 2 and "found 2" in why["refused"]
        still = (await session.execute(select(PlannedWorkout).where(
            PlannedWorkout.user_id == player_id, PlannedWorkout.is_active.is_(True)
        ))).scalars().all()  # fmt: skip
        assert len(still) == 5 and all(item.version == 2 for item in still)

        code, done = await run(session, [*base, "--commit", "--expect", "2"], today=today)
        assert (code, done["committed"], done["rows"]) == (0, True, 2)
        active = (await session.execute(select(PlannedWorkout).where(
            PlannedWorkout.user_id == player_id, PlannedWorkout.is_active.is_(True)
        ))).scalars().all()  # fmt: skip
        audits = (await session.execute(select(Analysis.context_packet).where(
            Analysis.user_id == player_id, Analysis.analysis_type == AUDIT_TYPE_EDITED
        ))).scalars().all()  # fmt: skip
        # Plain values before the last dry run, whose rollback expires every loaded row.
        seen = {
            (item.title, item.workout_date): {
                "id": item.id, "version": item.version, "source": item.source,
                "minutes": item.planned_duration_min, "target": item.intensity_target,
                "structured": item.structured_workout,
            }
            for item in active
        }  # fmt: skip
        again, rerun = await run(session, base, today=today)

    new_b = seen[(B_TITLE, today)]
    new_a = seen[(A_TITLE, today + timedelta(days=5))]
    for new in (new_a, new_b):
        assert new["version"] == 3 and new["source"] == OPERATOR_EDIT_SOURCE
        assert new["minutes"] == 25 and new["target"] == "Dumbbells 3 × 8"
        assert not names_a_swapped_move(new["structured"])
    assert "glute bridge" in new_a["structured"]["summary"]
    assert "goblet squat" in new_b["structured"]["summary"]
    # A completed session, a past one and a ride are left exactly as they were.
    untouched = {ids[key] for key in ("a_done", "a_past", "ride")}
    assert untouched <= {item["id"] for item in seen.values()}
    assert len(audits) == 2 and {item["reason"] for item in audits} == {REASON}
    assert {item["replacedPlannedWorkoutId"] for item in audits} == {
        str(ids["b_today"]),
        str(ids["a_next"]),
    }
    old_texts = {entry["replacedId"]: entry["oldStructuredWorkout"] for entry in done["report"]}
    assert old_texts[str(ids["a_next"])]["summary"] == OLD_A
    assert (again, rerun["rows"]) == (0, 0)


@pytest.mark.asyncio
async def test_on_postgres_a_replaced_session_leaves_the_watch_at_his_next_tap(
    db_conn: AsyncConnection,
) -> None:
    """Same day, same name: without 402 the old copy stayed and the new never went up."""

    today = date(2026, 12, 5)

    class _Watch(_FakeWatch):
        def __init__(self) -> None:
            super().__init__()
            self.by_id: dict[str, str] = {}
            self.sent: list[dict[str, object]] = []

        def upload_and_schedule_workout(self, workout_json, calendar_date):  # type: ignore[no-untyped-def]
            scheduled = super().upload_and_schedule_workout(workout_json, calendar_date)
            self.by_id[str(scheduled.workout_id)] = str(workout_json["workoutName"])
            self.sent.append(workout_json)
            return scheduled

        def delete_scheduled_workout(self, workout_id, schedule_id):  # type: ignore[no-untyped-def]
            super().delete_scheduled_workout(workout_id, schedule_id)
            self.names.discard(self.by_id.get(str(workout_id), ""))

    async with AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    ) as session:
        player, rows = await _seed(session, today)
        watch = _Watch()
        service = StrengthWatchService(session)
        first = await service.put_on_watch(player, today=today, client=watch)
        assert sorted(first.placed) == sorted(
            [watch_name_for(B_TITLE, today), watch_name_for(A_TITLE, today + timedelta(days=5))]
        )
        unchanged = await service.put_on_watch(player, today=today, client=watch)
        assert unchanged.removed == [] and unchanged.placed == []

        await swap_sessions(session, [rows["b_today"], rows["a_next"]], reason=REASON)
        await session.commit()
        second = await service.put_on_watch(player, today=today, client=watch)
        statuses = (await session.execute(select(Analysis.context_packet).where(
            Analysis.user_id == player.id, Analysis.analysis_type == AUDIT_TYPE
        ))).scalars().all()  # fmt: skip

    assert sorted(second.removed) == sorted(first.placed)
    assert sorted(second.placed) == sorted(first.placed)
    assert len(watch.deleted) == 2
    resent = json.dumps(watch.sent[-2:])
    assert "Glute bridge" in resent and "Goblet squat" in resent
    assert "Step-up" not in resent and "Reverse lunge" not in resent
    assert sorted(row["status"] for row in statuses) == sorted(
        [STATUS_PLACED] * 4 + [STATUS_REMOVED] * 2
    )


def test_every_line_is_in_the_signed_off_draft() -> None:
    draft = " ".join(DRAFT.read_text(encoding="utf-8").replace("\n> ", " ").split())
    for words in (
        _STRENGTH_A_MOVES,
        _STRENGTH_B_MOVES,
        f"{HARDER_VERSIONS}; 2 reps in reserve",
        INTERNAL_SOURCE_BASIS[OPERATOR_EDIT_SOURCE],
    ):
        assert " ".join(words.split()) in draft, words


@pytest.mark.asyncio
async def test_on_postgres_a_copy_whose_row_cannot_be_found_stays_on_the_watch(
    db_conn: AsyncConnection,
) -> None:
    """Only a row known to be inactive counts as replaced; an unknown one is left alone."""

    today = date(2026, 12, 5)
    async with AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    ) as session:
        player, _rows = await _seed(session, today)
        unknown_row = watch_name_for(B_TITLE, today)
        no_row = watch_name_for(A_TITLE, today + timedelta(days=5))
        for name, day, row_id in (
            (unknown_row, today, str(uuid.uuid4())),
            (no_row, today + timedelta(days=5), None),
        ):
            session.add(
                Analysis(
                    user_id=player.id,
                    activity_id=None,
                    analysis_type=AUDIT_TYPE,
                    subject_date=day,
                    generated_at_utc=datetime(2026, 12, 5, 0, 8),
                    prompt_version="strength-watch:v1",
                    verdict=None,
                    context_packet={
                        "status": STATUS_PLACED,
                        "name": name,
                        "plannedWorkoutId": row_id,
                        "workoutId": "w-0",
                        "scheduleId": "s-0",
                    },
                    output_markdown="",
                    raw_response={},
                )  # fmt: skip
            )
        await session.commit()
        watch = _FakeWatch()
        watch.names.update({unknown_row, no_row})
        result = await StrengthWatchService(session).put_on_watch(player, today=today, client=watch)

    assert result.removed == [] and watch.deleted == []
    assert sorted(result.already_there) == sorted([unknown_row, no_row])

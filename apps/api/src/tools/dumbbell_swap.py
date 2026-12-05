"""Swap two dumbbell moves in his upcoming sessions, on Craig's decision (Batch 402).

On 24 Nov 2026 Mark said the reverse lunge (Dumbbells A) and the step-up (Dumbbells B) were
hard on his knees. Craig chose a glute bridge and a goblet squat in their place (5 Dec,
Decision #524). The next plan's template, the watch's moves and A's harder-version line
change in code; this command changes the sessions already planned.

Run inside the api container (``PYTHONPATH=/app python -m src.tools.dumbbell_swap ...``).
Each upcoming planned Dumbbells A or B that still names a swapped move becomes a new version
of itself: the old row is made inactive, and the new one keeps its date, block, title,
length and dose with only the move names changed. The new row is stamped ``operator_edit``
("changed by Craig, not by you"), and an audit row (``workout_edited``) records the reason
and the row it replaced. A dry run by default; ``--commit`` writes in one transaction and
refuses unless it finds exactly ``--expect`` rows. Either way it prints each row's old text,
so the write can be undone. Nothing here writes to Garmin or Zwift: his watch picks up the
new versions the next time he puts the week on it (``services.strength_watch``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import UTC, date, datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Analysis, PlannedWorkout
from src.models.profile import Profile
from src.services.garmin_strength_export import moves_for

#: Each move as the stored rows name it, and what takes its place.
REPLACEMENTS: Final = (
    ("reverse lunge (each leg)", "glute bridge"),
    ("step-up (each leg)", "goblet squat"),
)
OPERATOR_EDIT_SOURCE: Final = "operator_edit"
AUDIT_TYPE_EDITED: Final = "workout_edited"
AUDIT_PROMPT_VERSION: Final = "workout-edited:v1"
#: A reason is one short sentence the coach can quote on a phone (as a move's is).
REASON_MAX_CHARS: Final = 280


def swapped(value: Any) -> Any:
    """``value`` with every swapped move renamed, wherever a string in it names one."""

    if isinstance(value, str):
        for old, new in REPLACEMENTS:
            value = value.replace(old, new)
        return value
    if isinstance(value, dict):
        return {key: swapped(item) for key, item in value.items()}
    if isinstance(value, list):
        return [swapped(item) for item in value]
    return value


def names_a_swapped_move(structured: Any) -> bool:
    return bool(swapped(structured) != structured)


def checked_reason(reason: str) -> str:
    text = " ".join((reason or "").split())
    if not text:
        raise SystemExit("A reason is required: one short sentence the coach can quote.")
    if len(text) > REASON_MAX_CHARS:
        raise SystemExit(f"The reason is over {REASON_MAX_CHARS} characters.")
    return text


async def sessions_to_swap(
    session: AsyncSession, *, user_id: uuid.UUID, start: date
) -> list[PlannedWorkout]:
    """His planned Dumbbells A and B from ``start`` on that still name a swapped move."""

    rows = (
        (
            await session.execute(
                select(PlannedWorkout)
                .where(
                    PlannedWorkout.user_id == user_id,
                    PlannedWorkout.is_active.is_(True),
                    PlannedWorkout.status == "planned",
                    PlannedWorkout.workout_date >= start,
                )
                .order_by(PlannedWorkout.workout_date, PlannedWorkout.title)
            )
        )
        .scalars()
        .all()
    )
    return [
        row
        for row in rows
        if moves_for(row.title) is not None and names_a_swapped_move(row.structured_workout)
    ]


async def _next_version(session: AsyncSession, user_id: uuid.UUID, day: date) -> int:
    current = await session.scalar(
        select(func.max(PlannedWorkout.version)).where(
            PlannedWorkout.user_id == user_id, PlannedWorkout.workout_date == day
        )
    )
    return int(current or 0) + 1


async def swap_sessions(
    session: AsyncSession,
    rows: list[PlannedWorkout],
    *,
    reason: str,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Write each row as a new version with the moves swapped; the caller commits."""

    text = checked_reason(reason)
    moment = now or datetime.now(UTC).replace(tzinfo=None)
    report: list[dict[str, Any]] = []
    for row in rows:
        version = await _next_version(session, row.user_id, row.workout_date)
        row.is_active = False
        await session.flush()
        replacement = PlannedWorkout(
            user_id=row.user_id,
            plan_block_id=row.plan_block_id,
            workout_date=row.workout_date,
            version=version,
            title=row.title,
            workout_type=row.workout_type,
            status="planned",
            is_active=True,
            planned_duration_min=row.planned_duration_min,
            intensity_target=row.intensity_target,
            structured_workout=swapped(row.structured_workout),
            source=OPERATOR_EDIT_SOURCE,
        )
        session.add(replacement)
        await session.flush()
        changed = [
            {"from": old, "to": new}
            for old, new in REPLACEMENTS
            if old in json.dumps(row.structured_workout, ensure_ascii=False)
        ]
        session.add(
            Analysis(
                user_id=row.user_id,
                activity_id=None,
                analysis_type=AUDIT_TYPE_EDITED,
                subject_date=row.workout_date,
                generated_at_utc=moment,
                prompt_version=AUDIT_PROMPT_VERSION,
                verdict=None,
                context_packet={
                    "plannedWorkoutId": str(replacement.id),
                    "replacedPlannedWorkoutId": str(row.id),
                    "editedBy": "operator",
                    "reason": text,
                    "changed": changed,
                },
                output_markdown="",
                raw_response={},
            )
        )
        report.append(
            {
                "workoutDate": row.workout_date.isoformat(),
                "title": row.title,
                "replacedId": str(row.id),
                "newId": str(replacement.id),
                "newVersion": version,
                "changed": changed,
                "oldSource": row.source,
                "oldStructuredWorkout": row.structured_workout,
            }
        )
    return report


async def _profile_id(session: AsyncSession, given: uuid.UUID | None) -> uuid.UUID:
    if given is not None:
        return given
    ids = (await session.execute(select(Profile.id))).scalars().all()
    if len(ids) != 1:
        raise SystemExit(f"{len(ids)} profiles: pass --profile-id")
    return ids[0]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m src.tools.dumbbell_swap")
    parser.add_argument("--reason", required=True)
    parser.add_argument("--from", dest="start", type=date.fromisoformat, default=None)
    parser.add_argument("--profile-id", type=uuid.UUID, default=None)
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--expect", type=int, default=None, help="rows the commit must find")
    return parser


async def run(session: AsyncSession, argv: list[str], *, today: date) -> tuple[int, dict[str, Any]]:
    args = _parser().parse_args(argv)
    checked_reason(args.reason)
    user_id = await _profile_id(session, args.profile_id)
    rows = await sessions_to_swap(session, user_id=user_id, start=args.start or today)
    if args.commit and args.expect is None:
        return 2, {"refused": "pass --expect with the number of rows the dry run found"}
    if args.commit and len(rows) != args.expect:
        return 2, {"refused": f"found {len(rows)} rows, expected {args.expect}"}
    report = await swap_sessions(session, rows, reason=args.reason)
    if args.commit:
        await session.commit()
    else:
        await session.rollback()
    return 0, {"committed": bool(args.commit), "rows": len(report), "report": report}


async def _main(argv: list[str]) -> int:
    from src.database import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        code, result = await run(session, argv, today=datetime.now(UTC).date())
    print(json.dumps(result, indent=2, default=str, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))

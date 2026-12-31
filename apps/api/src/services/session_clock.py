"""A session's clock times and durations, as the post-session reads are given them (Batch 396).

Every packet stored its times in UTC and every prompt asked for local ones, so the conversion
was the model's. In British Summer Time 17 of 100 reads gave the UTC
time as his own, an hour early, and one walk's end time was in neither. The same walk
called its timer moving time and its paused minutes standing still: the packet held three
durations and no word for the parts between them.

* :func:`with_local_times` puts the session's local start and end beside its UTC ones in the
  stored packet, and :func:`walk_session_time` names each part of a walk's time;
* :func:`session_prompt_view` is the packet as the model reads it: no UTC stamp anywhere, and
  for a walk the named parts in place of the three durations.

Pure: no database, no model call.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from src.models.coaching import Activity
from src.services.activity_dates import timezone_or_utc

#: Batch 422: a planned session he could have done since the app last heard from his watch
#: (``day_sessions``).
STATUS_NOT_KNOWN: Final = "not known"

_UTC: Final = "Utc"
#: A walk's three durations, which ``sessionTime`` names instead.
_WALK_DURATIONS: Final = ("durationMin", "elapsedDurationMin", "movingDurationMin")


def _parsed(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _local(value: Any, timezone_name: str | None) -> datetime | None:
    moment = _parsed(value)
    return moment.astimezone(timezone_or_utc(timezone_name)) if moment is not None else None


def local_minute(value: Any, timezone_name: str | None) -> str | None:
    """A UTC stamp as his own clock shows it, to the minute: ``2032-06-13 11:12``."""

    moment = _local(value, timezone_name)
    return moment.strftime("%Y-%m-%d %H:%M") if moment is not None else None


def minutes_since_end(packet: Mapping[str, Any]) -> int | None:
    """Whole minutes from the session's end to the read being written, or ``None`` without
    both times or when the end is the later one (Batch 417)."""

    activity = packet.get("activity")
    ended = _parsed(activity.get("endUtc")) if isinstance(activity, Mapping) else None
    written = _parsed(packet.get("generatedAtUtc"))
    if ended is None or written is None or written < ended:
        return None
    return int((written - ended).total_seconds() // 60)


def with_local_times(activity: Mapping[str, Any], timezone_name: str | None) -> dict[str, Any]:
    """An activity block with its local start and end beside the UTC ones."""

    return {
        **activity,
        "startLocal": local_minute(activity.get("startUtc"), timezone_name),
        "endLocal": local_minute(activity.get("endUtc"), timezone_name),
    }


def _minutes(seconds: float | int | None) -> int | None:
    return round(seconds / 60) if seconds is not None else None


def _gap(whole: int | None, part: int | None) -> int | None:
    return max(whole - part, 0) if whole is not None and part is not None else None


def _walk_statement(
    start: str | None,
    end: str | None,
    *,
    elapsed: int | None,
    recorded: int | None,
    moving: int | None,
    stopped: int | None,
    paused: int | None,
) -> str | None:
    if recorded is None:
        return None
    parts: list[str] = []
    if start and elapsed is not None:
        parts.append(
            f"Started at {start} and finished at {end}, {elapsed} minutes later."
            if end
            else f"Started at {start} and took {elapsed} minutes."
        )
    if elapsed is None or not paused:
        watch = f"The watch recorded {'all ' if elapsed is not None else ''}{recorded} minutes"
    else:
        watch = f"The watch recorded {recorded} of those minutes"
    if moving is None or stopped is None:
        parts.append(f"{watch}.")
    elif not stopped:
        parts.append(f"{watch}, all of them moving.")
    else:
        parts.append(f"{watch}: {moving} moving and {stopped} stopped.")
    if paused:
        parts.append(f"It was paused for the other {paused}.")
    return " ".join(parts)


def walk_session_time(activity: Activity, timezone_name: str | None) -> dict[str, Any]:
    """A walk's time, each part named by what it is.

    Garmin's three durations nest: start to finish holds the time the watch was recording,
    which holds the time he was moving. What lies between them is the watch paused, and the
    watch recording while he stood still.
    """

    start, end = _local(activity.start_utc, timezone_name), _local(activity.end_utc, timezone_name)
    start_clock = start.strftime("%H:%M") if start is not None else None
    end_clock = end.strftime("%H:%M") if end is not None else None
    elapsed = _minutes(activity.elapsed_duration_sec)
    recorded = _minutes(activity.duration_sec)
    moving = _minutes(activity.moving_duration_sec)
    stopped, paused = _gap(recorded, moving), _gap(elapsed, recorded)
    return {
        "startLocal": start_clock,
        "endLocal": end_clock,
        "startToFinishMin": elapsed,
        "recordedMin": recorded,
        "movingMin": moving,
        "stoppedMin": stopped,
        "pausedMin": paused,
        "statement": _walk_statement(
            start_clock,
            end_clock,
            elapsed=elapsed,
            recorded=recorded,
            moving=moving,
            stopped=stopped,
            paused=paused,
        ),
    }


def _with_local_stamps(value: Any, timezone_name: str | None) -> Any:
    """Every ``…Utc`` stamp, anywhere in the packet, as a ``…Local`` one."""

    if isinstance(value, Mapping):
        view: dict[str, Any] = {}
        for key, item in value.items():
            local = (
                local_minute(item, timezone_name)
                if isinstance(key, str) and key.endswith(_UTC)
                else None
            )
            if local is not None:
                view[f"{key.removesuffix(_UTC)}Local"] = local
            else:
                view[key] = _with_local_stamps(item, timezone_name)
        return view
    if isinstance(value, list | tuple):
        return [_with_local_stamps(item, timezone_name) for item in value]
    return value


def session_prompt_view(packet: Mapping[str, Any]) -> dict[str, Any]:
    """A post-session packet as its model reads it. ``packet`` is never changed."""

    profile = packet.get("profile")
    timezone_name = profile.get("timezone") if isinstance(profile, Mapping) else None
    view: dict[str, Any] = _with_local_stamps(packet, timezone_name)
    # Batch 422: told it could not know whether a session was done, a trial read said it was
    # still to do, or quoted the words. So the read is not given that session at all.
    if isinstance(rows := view.get("plannedWorkouts"), list):
        unseen = [
            row
            for row in rows
            if isinstance(row, Mapping) and row.get("status") == STATUS_NOT_KNOWN
        ]
        view["plannedWorkouts"] = [row for row in rows if row not in unseen]
        # Nor how his circuit differs from one, which names it.
        match = view.get("plannedMatch")
        if isinstance(match, Mapping) and match.get("plannedWorkoutId") in {
            row.get("id") for row in unseen
        }:
            del view["plannedMatch"]
    if not isinstance(packet.get("sessionTime"), Mapping):
        return view
    activity = view.get("activity")
    if isinstance(activity, Mapping):
        view["activity"] = {
            key: value for key, value in activity.items() if key not in _WALK_DURATIONS
        }
    week = view.get("activeRecoveryContext")
    if isinstance(week, Mapping):
        view["activeRecoveryContext"] = {
            ("totalRecordedMin" if key == "totalDurationMin" else key): value
            for key, value in week.items()
        }
    return view

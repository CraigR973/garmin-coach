"""Strength watching-brief engine (Batch 19).

19.1 Classify strength / non-cycling sessions from already-synced Garmin
     activities, reusing the Batch 8 ``exclude_from_recovery`` flag (Decision
     #49).  No new ingestion — all data comes from the ``activities`` table.

19.2 Compute deterministic frequency / volume / load-proxy rollups over two
     rolling windows (4 weeks, 12 weeks) so the pattern is inspectable and
     unit-testable without a database.

19.3 ``StrengthBriefService.brief`` is the DB wrapper that reads the rows and
     calls the pure functions.  The result is advisory-only.

19.4 Recovery-isolation invariant: this module never touches verdict, recovery
     decision, or morning-analysis state.  The ``exclude_from_recovery`` flag is
     *read* for classification but never *written* or used to feed recovery
     signals — see Decision #49 / #80.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Activity
from src.models.profile import Profile
from src.services.bulk_history_reads import without_activity_raw_summary

# ---------------------------------------------------------------------------
# Rolling window sizes
# ---------------------------------------------------------------------------

WINDOW_4W_DAYS = 28
WINDOW_12W_DAYS = 84
RECENT_SESSIONS_MAX = 10

#: Two weekly rates closer than this are the same rate.
_LEVEL_RATES: Final = 0.05


# ---------------------------------------------------------------------------
# Plain data types (no DB dependency — testable as pure values)
# ---------------------------------------------------------------------------


#: Batch 368.3 (FC360-04): words in a session's name that mean it was loaded. Anything
#: else is his bodyweight circuit, which kept the frequency "steady" in a fortnight with
#: no loaded leg session. (The same words as ``post_strength_analysis.session_load``.)
LOADED_NAME_WORDS = ("dumbbell", "weights", "kettlebell", "barbell")


def is_loaded_session(activity_name: str | None) -> bool:
    """A lifting session, by its name; otherwise a circuit (Batch 368.3)."""

    return any(word in (activity_name or "").lower() for word in LOADED_NAME_WORDS)


@dataclass(frozen=True)
class StrengthSession:
    activity_id: uuid.UUID
    activity_name: str
    activity_type: str
    session_date: date
    duration_min: int | None
    training_load: float | None


@dataclass(frozen=True)
class WindowStats:
    """Rollup stats for one rolling window."""

    session_count: int
    total_duration_min: int
    total_load_proxy: float
    sessions_per_week: float
    #: Batch 368.3: loaded sessions and bodyweight circuits, counted apart.
    loaded_sessions: int = 0
    circuit_sessions: int = 0


@dataclass(frozen=True)
class StrengthBriefResult:
    as_of_date: date
    window_4w: WindowStats
    window_12w: WindowStats
    recent_sessions: list[StrengthSession]
    trend: str  # "increasing" | "stable" | "decreasing" | "mixed" | "insufficient_data"
    trend_reason: str
    #: Batch 413: the loaded sessions alone, in the last fortnight and in the one before.
    #: ``trend`` and its reason count his circuits too, so neither says how often he lifts.
    loaded_last_fortnight: int = 0
    loaded_fortnight_before: int = 0


# ---------------------------------------------------------------------------
# 19.1 — Strength-session classifier
# ---------------------------------------------------------------------------


def is_strength_activity(activity: Activity) -> bool:
    """Return True when the activity is a strength/non-cycling session.

    Delegates entirely to the stored ``exclude_from_recovery`` flag set during
    Garmin sync (Batch 2/8): if ``"strength"`` appears in the Garmin
    ``activityType.typeKey``, the row is flagged at ingestion time.  Using the
    stored flag keeps this module free of duplicate type-key logic and ensures
    the classification is consistent with the recovery-isolation invariant (#49).
    """
    return bool(activity.exclude_from_recovery)


# ---------------------------------------------------------------------------
# 19.2 — Deterministic rollup engine (pure functions)
# ---------------------------------------------------------------------------


def _window_stats(sessions: Sequence[StrengthSession], window_days: int) -> WindowStats:
    session_count = len(sessions)
    total_duration_min = sum(s.duration_min or 0 for s in sessions)
    total_load_proxy = sum(s.training_load or 0.0 for s in sessions)
    weeks = window_days / 7
    loaded = sum(1 for s in sessions if is_loaded_session(s.activity_name))
    return WindowStats(
        session_count=session_count,
        total_duration_min=total_duration_min,
        total_load_proxy=round(total_load_proxy, 2),
        sessions_per_week=round(session_count / weeks, 2) if weeks > 0 else 0.0,
        loaded_sessions=loaded,
        circuit_sessions=session_count - loaded,
    )


def rate_words(rate: float) -> str:
    """A weekly rate to one decimal, a half rounded up as the card's own figure is.

    Python rounds 2.25 to 2.2 and the browser to 2.3, so the card gave him both.
    """

    return str(Decimal(str(rate)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def against_twelve_weeks(trend: str, four: float, twelve: float) -> tuple[bool, str]:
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
        f"Circuits included, the 4-week rate ({rate_words(four)}/wk) is "
        f"{'still ' if against else ''}{side} the 12-week rate ({rate_words(twelve)}/wk)"
    )


def _whole_trend(trend: str, reason: str, four: float, twelve: float) -> tuple[str, str]:
    """A rise or a fall over two fortnights, named as one only when the 12 weeks agree.

    After a quiet fortnight two ordinary weeks read as "increasing", however far below his
    usual rate they left him. Batch 417 put that right in the strength read alone; the
    Trends card and the handover take it from here (Batch 426).
    """

    against, compared = against_twelve_weeks(trend, four, twelve)
    if not against:
        return trend, reason
    direction = "rise" if trend == "increasing" else "fall"
    return "mixed", f"{reason} {compared}, so this is not a {direction} overall."


def compute_strength_rollup(
    all_sessions: Sequence[StrengthSession],
    *,
    as_of_date: date,
    window_4w_days: int = WINDOW_4W_DAYS,
    window_12w_days: int = WINDOW_12W_DAYS,
) -> StrengthBriefResult:
    """Compute rolling frequency / volume / load rollups over two windows.

    Trend is derived by comparing the first-half vs second-half of the 4-week
    window (two 2-week halves), then held against the 12-week rate (Batch 426).
    Takes plain ``StrengthSession`` sequences so the function is testable without
    a database.
    """
    cutoff_4w = as_of_date - timedelta(days=window_4w_days)
    cutoff_12w = as_of_date - timedelta(days=window_12w_days)
    mid_point = as_of_date - timedelta(days=window_4w_days // 2)

    sessions_4w = [s for s in all_sessions if s.session_date > cutoff_4w]
    sessions_12w = [s for s in all_sessions if s.session_date > cutoff_12w]

    prior_half = [s for s in sessions_4w if s.session_date <= mid_point]
    recent_half = [s for s in sessions_4w if s.session_date > mid_point]

    # Trend: compare the two 2-week halves of the 4-week window.
    half_weeks = (window_4w_days / 2) / 7
    if len(sessions_4w) < 2:
        trend = "insufficient_data"
        trend_reason = (
            f"Only {len(sessions_4w)} strength session(s) in the last {window_4w_days} days."
        )
    else:
        recent_rate = len(recent_half) / half_weeks
        prior_rate = len(prior_half) / half_weeks
        if prior_rate == 0:
            if recent_rate > 0:
                trend = "increasing"
                trend_reason = f"Sessions resuming ({recent_rate:.1f}/wk recent vs none prior)."
            else:
                trend = "stable"
                trend_reason = "No sessions in either half of the 4-week window."
        else:
            change_pct = (recent_rate - prior_rate) / prior_rate
            if change_pct > 0.25:
                trend = "increasing"
                trend_reason = (
                    f"Recent 2-week rate ({recent_rate:.1f}/wk) up "
                    f"from prior 2-week rate ({prior_rate:.1f}/wk)."
                )
            elif change_pct < -0.25:
                trend = "decreasing"
                trend_reason = (
                    f"Recent 2-week rate ({recent_rate:.1f}/wk) down "
                    f"from prior 2-week rate ({prior_rate:.1f}/wk)."
                )
            else:
                overall_rate = rate_words(len(sessions_4w) / (window_4w_days / 7))
                trend = "stable"
                trend_reason = (
                    f"Frequency holding at ~{overall_rate}/wk over {window_4w_days} days."
                )

    stats_4w = _window_stats(sessions_4w, window_4w_days)
    stats_12w = _window_stats(sessions_12w, window_12w_days)
    # With nothing before the four weeks, the longer rate is only the same sessions spread thin.
    if len(sessions_12w) > len(sessions_4w):
        trend, trend_reason = _whole_trend(
            trend, trend_reason, stats_4w.sessions_per_week, stats_12w.sessions_per_week
        )

    recent_sessions = sorted(sessions_4w, key=lambda s: s.session_date, reverse=True)[
        :RECENT_SESSIONS_MAX
    ]

    return StrengthBriefResult(
        as_of_date=as_of_date,
        window_4w=stats_4w,
        window_12w=stats_12w,
        recent_sessions=list(recent_sessions),
        trend=trend,
        trend_reason=trend_reason,
        loaded_last_fortnight=sum(is_loaded_session(s.activity_name) for s in recent_half),
        loaded_fortnight_before=sum(is_loaded_session(s.activity_name) for s in prior_half),
    )


# ---------------------------------------------------------------------------
# 19.3 — DB service (thin wrapper over the pure engine)
# ---------------------------------------------------------------------------


class StrengthBriefService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def brief(
        self,
        player: Profile,
        *,
        as_of: date | None = None,
    ) -> StrengthBriefResult:
        """Query the already-synced activities and compute the strength brief.

        Only reads ``activities`` rows where ``exclude_from_recovery=True``.
        Never writes; the result is advisory only and never alters verdict/
        recovery state (Decision #49 / #80).
        """
        end = as_of or date.today()
        start = end - timedelta(days=WINDOW_12W_DAYS)

        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(
                        Activity.user_id == player.id,
                        Activity.exclude_from_recovery.is_(True),
                        Activity.start_utc
                        >= datetime(start.year, start.month, start.day, tzinfo=UTC).replace(
                            tzinfo=None
                        ),
                    )
                    .order_by(Activity.start_utc.asc())
                )
            )
            .scalars()
            .all()
        )

        sessions = [
            StrengthSession(
                activity_id=row.id,
                activity_name=row.activity_name,
                activity_type=row.activity_type,
                session_date=row.start_utc.date(),
                duration_min=(
                    round(row.duration_sec / 60) if row.duration_sec is not None else None
                ),
                training_load=(float(row.training_load) if row.training_load is not None else None),
            )
            for row in rows
            if row.start_utc.date() <= end
        ]

        return compute_strength_rollup(sessions, as_of_date=end)

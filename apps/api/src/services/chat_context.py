"""Ask-time chat context assembly (Batch 178).

Brief chat used to see exactly one thing: the ``context_packet`` frozen onto a
read when it was generated, plus that read's own markdown. Everything else the
app computes — the week ahead, the trend series, the latest review's
conclusions, a session completed after the read was written — was invisible, so
a question whose answer is rendered one tab away got an honest refusal. Mark
reported the effect on 2026-07-30: the conversation feels "almost disconnected"
from the app.

Kickoff decisions (Batch 178.2 / 178.3, ``/batch-start``):

* **The stored packet stays the read's own record; it is not rebuilt.** The
  read's markdown was written *from* that packet, so rebuilding it at ask-time
  would let the chat contradict the very text it is explaining (and would re-run
  the whole morning assembly on every question). A freshly assembled
  :data:`APP_STATE_KEY` block is layered *alongside* it instead, and every
  figure in that block is labelled as true-now rather than as what the read saw.
* **One notion of "current".** Whether the read still reflects Mark's latest
  check-in is decided with Batch 159's :func:`manual_entry_input_version`
  compared against the check-in version the packet itself recorded — not a
  second staleness rule invented here.
* **Deterministic pre-assembly, not tool-use.** ``generate_anthropic_text`` has
  no tool support, so retrieval would mean extending the client and paying a
  round-trip per lookup. The app's builders are already deterministic, cheap and
  unit-tested, so chat pre-assembles a compact block from them
  (``TrainingWeekService.build_window``, ``TrendsService.windows`` +
  ``compute_year_on_year``, stored review rows). Revisit tool-use only if the
  block proves too coarse for the questions Mark actually asks.
* **Latest review = the conclusions Mark was already given.** The stored
  ``weekly_review`` / ``monthly_review`` rows are used rather than re-running
  ``ReviewService.preview``, which would recompute a rollup (plus strength brief
  and insights) on every question to reproduce a narrative the app has already
  written and shown him.
* **Token budget.** The block is capped at :data:`APP_STATE_CHAR_BUDGET`
  serialized characters. ``sinceThisRead``'s lists give way first, then whole
  sections in :data:`_DROP_ORDER`, then the trend series oldest-first, and
  anything dropped is *named* in ``omittedForLength`` — a truncation must never
  be able to read as "no such data", which is the failure mode this batch exists
  to remove. Batch 255 re-sized the cap after measuring that every real question
  overflowed the old one, so the naming was carrying weight it was never meant
  to: the honest "not in front of me" answer had become the normal answer.

Batch 179 opened the same assembly up to a conversation with no read at all.
An unanchored question ("just ask the coach", or a question from Sleep, which
has no ``Analysis`` of its own) gets the identical app-state block with no
frozen packet beside it and no ``sinceThisRead`` delta — there is no read for
anything to be *since* — plus an ``origin`` note saying which surface Mark asked
from, which seeds the conversation without fencing it. The same pass also
resolves today's adjustable workout from live plan rows rather than from a
frozen packet, so the propose affordance can be keyed on plan state (179.3).

The block is explanatory context only. It cannot move the deterministic
Green/Amber/Red colour or any floor, and a plan change still goes through the
propose/confirm rail (Decision #29).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import (
    Activity,
    Analysis,
    DailyMetric,
    KnowledgeBase,
    ManualEntry,
    MetricBaseline,
    PlannedWorkout,
    Sleep,
    TemperatureReading,
    WeatherDaily,
)
from src.models.profile import Profile
from src.services.analysis_currentness import manual_entry_input_version
from src.services.bedroom_overnight import night_window
from src.services.body_metrics import resolve_effective_vo2max, resolve_effective_weight_kg
from src.services.brief_app_sections import in_reading_order, printed
from src.services.brief_generation_status import (
    STATUS_FAILED,
    STATUS_GENERATING,
    STATUS_READY,
    BriefGenerationStatusService,
)
from src.services.bulk_history_reads import (
    temperature_series_columns,
    without_activity_raw_summary,
    without_sleep_raw_payload,
)
from src.services.chat_this_morning import ThisMorning, load_this_morning
from src.services.coach_policy import MODEL_HIDDEN_SECTIONS
from src.services.coach_ride_history import BIKE_TYPES, activity_states_with_previous
from src.services.coach_sections import (
    activity_state as _activity_state_shape,
)
from src.services.coach_sections import (
    chat_knowledge_base_section,
    daily_metric_packet,
    environment_section,
    thermal_review,
)
from src.services.coach_sections import (
    check_in_state as _check_in_state,
)
from src.services.coach_sections import (
    minutes as _minutes,
)
from src.services.coach_sections import (
    sleep_state as _sleep_state,
)
from src.services.daily_metric_phase import morning_first_order
from src.services.holiday_pause import HolidayPauseService, holiday_windows_covering_date
from src.services.interval_workout_editor import IntervalEditorSnapshot, editable_snapshot_for
from src.services.personal_baselines import baseline_band_packet
from src.services.plan_conversation import compact_view, load_waiting_draft
from src.services.plan_weeks import latest_plan_blocks, plan_week_row
from src.services.recent_mornings import (
    MorningCall,
    build_recent_mornings,
    load_morning_calls,
    todays_symptom_answer,
)
from src.services.reviews import ANALYSIS_TYPE_MONTHLY, ANALYSIS_TYPE_WEEKLY
from src.services.structured_workout_builder import is_indoor_bike_workout
from src.services.training_week import (
    ACTION_AUDIT_TYPES,
    TrainingWeekService,
    session_contents,
)
from src.services.trends import (
    BUCKET_MONTH,
    DEFAULT_LOOKBACK_DAYS,
    TrendsService,
    compute_year_on_year,
    window_json,
    window_key,
    year_on_year_json,
)
from src.services.workout_categories import is_bike_workout_type

APP_STATE_KEY = "appState"
APP_STATE_VERSION = 2

_HRV_FLOOR_QUESTION = re.compile(r"\b(?:floor|baseline|threshold)\b", re.IGNORECASE)


def _asks_about_hrv_floor(question: str | None) -> bool:
    """Limit the extra history read to an explicit HRV threshold challenge."""
    return bool(
        question
        and re.search(r"\bHRV\b", question, re.IGNORECASE)
        and _HRV_FLOOR_QUESTION.search(question)
    )


def _hrv_floor_history_packet(
    rows: Sequence[tuple[date, str, int | None]], *, start: date, end: date
) -> dict[str, Any]:
    """State the direction from dated wake observations, never from Mark's claim."""
    observations: list[dict[str, Any]] = []
    seen: set[date] = set()
    for day, phase, floor in sorted(rows, key=lambda row: (row[0], row[1] != "morning")):
        if day in seen:
            continue
        seen.add(day)
        observations.append({"date": day.isoformat(), "observationPhase": phase, "floorMs": floor})

    known = [row for row in observations if row["floorMs"] is not None]
    changes: list[dict[str, Any]] = []
    for previous, current in zip(known, known[1:], strict=False):
        old, new = previous["floorMs"], current["floorMs"]
        if old == new:
            continue
        changes.append(
            {
                "fromDate": previous["date"],
                "fromMs": old,
                "toDate": current["date"],
                "toMs": new,
                "direction": "rose" if new > old else "fell",
                "consecutiveDates": date.fromisoformat(current["date"])
                - date.fromisoformat(previous["date"])
                == timedelta(days=1),
            }
        )
    return {
        "requestedRange": {"startDate": start.isoformat(), "endDate": end.isoformat()},
        "observations": observations,
        "latestRecordedChange": changes[-1] if changes else None,
        "meaning": (
            "Garmin's lower personal HRV baseline recorded at wake, one observation "
            "per date with morning preferred over a settled fallback. Compare the "
            "dated values before agreeing with a claimed direction. This range "
            "cannot settle claims about older dates; fetch those dates. A gap between "
            "source dates does not prove which day a change happened. A floor "
            "change alone does not prove a change in Mark's physiology or alter "
            "the app's computed training call."
        ),
    }


#: Serialized-character ceiling for the whole app-state block, ~15k tokens.
#:
#: Measured, twice now, against Mark's real data rather than estimated. Batch
#: 255 found the previous comment ("a full block measures ~22k characters, so
#: trimming is a safety valve rather than routine") to be a false claim doing
#: load-bearing work: every real question overflowed 30,000, so the drop order
#: ran on every single answer, which is how he came to ask about his REM and be
#: told the nights were not in front of the coach.
#:
#: Batch 256 adds ``knowledgeBase``, ``dailyMetrics``, ``environment`` and
#: ``personalBaselines`` — **10,879 characters** built from live rows — and
#: re-measured rather than trusting arithmetic. Against 2026-09-05 production,
#: untrimmed with those four present: **48,315 on the morning brief, 46,865
#: unanchored, 57,093 on a twelve-day-stale weekly anchor.** At the old 45,000
#: the two ordinary anchors would have lost ``recentActivities`` and
#: ``latestReviews`` on every question, and the stale one ``sleepHistory`` as
#: well — reinstating, by growth, exactly the eviction Batch 255 removed.
#:
#: 55,000 is chosen so both ordinary anchors sit untrimmed with real headroom
#: (6,685 on the morning brief, 8,135 unanchored — the block drifted ~740
#: characters upward over a few hours of one day, and ``todayCheckIns`` is
#: unbounded, so headroom is not decoration). The stale anchor is *deliberately*
#: left to the trimmer: at 55,000 it lands on 54,242 by shedding two of its own
#: oldest delta entries and keeps ``sleepHistory``, ``recentActivities`` and
#: ``latestReviews`` intact. That is precisely the behaviour Batch 255 built
#: :data:`_SINCE_READ_TRIM_ORDER` to produce, and sizing above 57,093 to spare a
#: state 255.1 already made self-releasing would turn that order into dead code.
#:
#: **Batch 289 moves it to 60,000**, by the same method: it adds ``recentMornings``
#: (4,032-4,338 characters), and re-measured rather than subtracted. Against
#: production with the section present, untrimmed: **50,757 unanchored and 51,167
#: on that morning's brief (2026-09-26), and 55,502 replaying the 24 Sep 11:34
#: question** — an upper bound, since the replay counts check-ins logged after the
#: question. At 55,000 that busy day would have lost ``recentActivities`` on every
#: answer: the regime Batch 255 removed. At 60,000 the ordinary blocks keep
#: 8,833-9,243 characters of headroom, above the 6,685-8,135 Batch 256 sized for,
#: and the busy day keeps 4,498.
#:
#: Measure untrimmed. The branch first recorded the 24 Sep replay as 52,256: that
#: was the block *after* the old budget had already dropped ``recentActivities``.
# Batch 344: the 10 Oct production replay needs a compact ride comparison when
# recentActivities is trimmed. At 60,000 chars, retaining that comparison also
# evicted sleepHistory. The first 61,500 ceiling preserved both on 10 Oct, but
# the older-read delta grew by 12 Oct and evicted sleepHistory again. The
# read-only 12 Oct replay retained both at 62,500 (61,819 chars); the extra
# ceiling is about 250 input tokens on saturated questions versus 61,500.
APP_STATE_CHAR_BUDGET = 62_500

WEEK_AHEAD_DAYS = 7
TREND_BUCKET = BUCKET_MONTH
TREND_WINDOW_COUNT = 6
RECENT_ACTIVITY_DAYS = 21
RECENT_ACTIVITY_LIMIT = 10
SLEEP_HISTORY_NIGHTS = 14
REVIEW_CONCLUSION_MAX_CHARS = 900
SINCE_READ_EVENT_LIMIT = 10
#: Batch 341 (AI329-04): today's check-ins were the one list with no bound. He files
#: two or three a day, so this binds only on an unusual day, and then it keeps the
#: day's first entry, the morning one that usually holds what a question is about.
TODAY_CHECK_IN_LIMIT = 5
TODAY_CHECK_INS_OMISSION = "todayCheckIns.entries(between)"
TRUNCATED_SUFFIX = "..."

logger = logging.getLogger(__name__)

TRENDS_MEANING = (
    "Deterministic per-window means/medians over the metric history the Trends tab "
    "renders. These are series measured and stored by the app; a direction stated "
    "here is the app's recorded trend, not independent proof of what Mark's body or "
    "own device showed."
)

#: Batch 256. Four categories bear on almost any question Mark asks and, until
#: this batch, existed only inside a generated read's frozen packet — so the same
#: question answered from Home and from the morning brief got two different
#: coaches. Each is built from live rows at ask time, which is strictly better
#: than the packet copy it replaces: the knowledge base is edited *between*
#: reads (the seed fills only missing sections; production is changed by
#: read-modify-write or the wholesale admin PUT), so a copy can state a rule
#: Mark has since changed.

KNOWLEDGE_BASE_MEANING = (
    "Mark's own profile, rules, protocols and confirmed learned context, read from "
    "his live record when he asked rather than copied from an earlier read - so a "
    "rule he has changed since reads as changed. When he asks what one of his own "
    "targets is, or why it is what it is, the answer is here. `basis` says, in "
    "words you may use with him, how a rule was arrived at; the `source` beside it "
    "is an internal label, so give him the basis and never the label."
)

DAILY_METRICS_MEANING = (
    "Today's Garmin wake observation as it stands now - readiness, HRV, resting "
    "heart rate, body battery and training load. `today` is null when Garmin has "
    "not written one for today yet, which is not the same as a reading of zero."
)

ENVIRONMENT_MEANING = (
    "Last night's bedroom climate and the overnight weather around it, from the "
    "live temperature record. `thermalReview` is null while Mark is away on a "
    "holiday, because the bedroom is not being slept in - not because the app has "
    "no readings for it."
)

#: Batch 416: every measure that has a usual range, one row each. Batch 256 gave the
#: conversation four of them, for room, and since Batch 408 the prompt has called the list
#: complete, so asked from Home the coach could say his readiness has no usual range while
#: the brief gave it one. Twelve rows take less room than the four objects did.
PERSONAL_BASELINE_COLUMNS = ("measure", "usual", "usualRangeLow", "usualRangeHigh", "days")
#: The unit beside a measure's name, where a bare figure could be misread. Batch 230: a
#: stage percentage never appears without what it is a share of.
_BASELINE_UNITS = {
    "hrv_7_day_avg_ms": "ms",
    "resting_heart_rate_bpm": "bpm",
    "average_spo2_pct": "%",
    "average_respiration": "breaths a minute",
    "rem_sleep_pct": "% of measured sleep",
}

#: Batch 289. ``plannedWorkouts`` are the plan's rows, and the coach once read
#: them as the whole truth: it called a session "unmodified" that the morning had
#: cut and Mark had approved.
#: Batch 381 (379's case #33): on 2 Nov 2026 the coach told Mark his record showed his
#: own Today-card move, with no reason logged, for a session Craig had moved. A moved
#: session in weekAhead now says who moved it (``basis``) and, for Craig's moves, why.
MOVED_SESSION_MEANING = (
    "In weekAhead, a session's basis says how it reached that day; moveReason, when "
    "present, is why Craig moved it."
)

TODAY_PLANNED_WORKOUTS_MEANING = (
    "Today's sessions as planned. What this morning's read did to them, and whether "
    "Mark approved the change, is in recentMornings - check there before saying a "
    "session is unchanged. Each session's contents, here and in weekAhead, is the "
    "session as his plan prescribes it - its exercises or steps, sets and reps, "
    "effort and rest - so give him that when he asks how to do a session. " + MOVED_SESSION_MEANING
)

#: Batch 364 (AI358-01): on 1 Nov 2026 the coach could not tell a held morning from a
#: late one; it told Mark to ride as planned and that checking in "may trigger that
#: read", more than an hour after he had. Where today's written brief is, from its status row.
TODAYS_BRIEF_WRITTEN = "written"
TODAYS_BRIEF_WRITING = "writing"
TODAYS_BRIEF_WAITING_FOR_DATA = "waiting_for_watch_data"
TODAYS_BRIEF_DID_NOT_FINISH = "did_not_finish"
TODAYS_BRIEF_NOT_STARTED = "not_started"
TODAYS_BRIEF_MEANING = (
    "Where this morning's written brief is. `written`: it is written. `writing`: it is "
    "being written now. `waiting_for_watch_data`: last night's watch data has not reached "
    "the app (his watch has not synced, or Garmin refused the app), so today's call was "
    "made without it: the careful call in recentMornings, read as Not enough data. His "
    "check-in, if he made one, is saved; checking in again will not bring the data, and "
    "once his watch has synced, Try again on Home writes the brief. `did_not_finish`: "
    "today's call stands and only the written brief failed. `not_started`: there is no "
    "call yet today (he has not checked in, and it is before the 11:00 read). `since` is "
    "when it last changed, in UTC."
)

PERSONAL_BASELINES_MEANING = (
    "His own usual and usual range for every measure that has one, a row each in `columns` "
    "order, over the days from `fromDate` to `toDate` (`days` is how many had a reading) - "
    "what is normal for Mark, not for a population. Check a figure against his own row "
    "before calling it high or low."
)

#: Batch 380: the weeks of his plan the coach can name. Batch 379's review found it
#: misnaming the phase of part of a period: no week's name or type reached the
#: conversation anywhere. Six weeks back matches the brief's six-week readiness trend,
#: the stretch he is most often summing up.
#:
#: A dated six-week series of wake readings was built beside it and measured out: at
#: all nine real question moments of 2-7 Nov 2026 the block was already trimmed through
#: sleep history even on v31 (recent sessions, review prose and sleep history gone at
#: every one, the mornings too on 2-3 Nov), and the series, at about 1,500 characters,
#: was trimmed with them every time. A stretch of readings is checked with
#: ``get_daily_metrics`` instead (about 15 mornings a lookup; the prompt says to ask for
#: a longer stretch as several ranges in one go).
PLAN_WEEKS_LOOKBACK_DAYS = 42

#: Rows under one ``columns`` list rather than one object per week: the block is full,
#: and the rows are about 770 characters where objects were about 1,350.
PLAN_WEEK_COLUMNS = ("startDate", "endDate", "name", "weekType")

PLAN_WEEKS_MEANING = (
    "His plan's weeks from six weeks back through the week ahead, oldest first, as rows "
    "in `columns` order, named as his plan names them (PN3 W02 is week 2 of Plan No. 3)."
)

#: Read types that hold a conversation today; a newer one of the same type
#: supersedes the read being discussed.
_READ_TYPES = ("morning", "post_workout", "post_walk", "post_strength", "post_flexibility")

#: Statuses that mean a planned workout is no longer live to adjust.
_CLOSED_WORKOUT_STATUSES = frozenset({"completed", "skipped"})

#: Surfaces the coach can be opened from, and how the prompt names each one.
#: Batch 179.4: the origin *seeds* the conversation — "we're talking about last
#: night's sleep" — without fencing it to that subject. The client sends a kind,
#: never a sentence: an unrecognised value falls back to
#: :data:`DEFAULT_ORIGIN_KIND` and the raw string is never interpolated into the
#: prompt, so this field cannot become an injection route (Decision #243's rule
#: that Mark's words are data, applied to the app's own controls).
ORIGIN_KINDS: dict[str, str] = {
    "general": "no particular page - he just opened the coach",
    "home": "his home screen",
    "morning_brief": "this morning's brief",
    "sleep": "his sleep page",
    "week": "his week and delivery page",
    "workout": "a workout's detail sheet",
    "trends": "his trends page",
    "reviews": "his weekly and monthly reviews",
    "weekly_review": "the weekly review the coach sent him",
    "state_change": "a change the coach noticed for him",
    "environment": "his bedroom climate page",
    "breathwork": "his breathwork brief",
    "strength": "his strength brief",
    "walking": "his walking brief",
    "check_in": "his check-in",
    # Batch 324: the plan builder, where his proposed next plan waits for him.
    "next_plan": "the plan builder, where his proposed next plan is waiting",
}
DEFAULT_ORIGIN_KIND = "general"


def normalize_origin_kind(kind: str | None) -> str:
    """Coerce a client-supplied origin to one this module knows how to describe."""
    if kind is not None and kind in ORIGIN_KINDS:
        return kind
    return DEFAULT_ORIGIN_KIND


@dataclass(frozen=True)
class CoachOrigin:
    """Where Mark opened the conversation from, for an unanchored question."""

    kind: str = DEFAULT_ORIGIN_KIND
    subject_date: date | None = None

    @property
    def label(self) -> str:
        return ORIGIN_KINDS[normalize_origin_kind(self.kind)]


#: Dropped in this order when the block exceeds the budget: recent sessions and
#: review prose first (largest, and most reconstructable from the rest), sleep
#: history next, and ``knowledgeBase`` last of all. ``weekAhead``, ``today``,
#: ``todayCheckIns`` and (Batch 355) ``todaysSymptomAnswer`` are small and
#: load-bearing, so they are never dropped; the trend series is trimmed
#: oldest-first only after everything above has gone.
#:
#: Batch 256 adds ``knowledgeBase`` at the end because it is the only one of the
#: four new sections large enough to buy anything back — 8,442 characters
#: against 677, 767 and 993. Dropping today's readiness, last night's bedroom or
#: his own bands would cost a load-bearing fact for a rounding error, so those
#: three are undroppable for the same reason ``today`` is.
#:
#: Batch 289 adds ``recentMornings`` — what each of the last seven mornings did to
#: its sessions and whether Mark approved it, about 4,000 characters — after
#: sleep history and before the knowledge base. It is what his "you cut my week"
#: questions turn on, so it outlasts the history sections; a dropped copy is
#: named, and the read behind each day can be fetched back with ``get_read``.
#:
#: Batch 380 adds ``planWeeks`` (about 770 characters) after sleep history and before
#: ``recentMornings``. Measured on the nine real question moments of 2-7 Nov 2026, the
#: block sat so close to its budget that a never-dropped ``planWeeks`` pushed the
#: mornings out of one answer v31 had kept them in. What each morning
#: did to his sessions is what more of his questions turn on, so the mornings outlast
#: it, and a dropped ``planWeeks`` is fetched back with ``get_planned_workouts``, whose
#: rows carry their ``planWeek``.
_DROP_ORDER = (
    "recentActivities",
    "latestReviews",
    "sleepHistory",
    "planWeeks",
    "recentMornings",
    "knowledgeBase",
)

#: ``sinceThisRead``'s unbounded lists, trimmed oldest-first *before* any whole
#: section drops (Batch 255).
#:
#: The old comment called ``sinceThisRead`` "small and load-bearing" and exempted
#: it from trimming entirely. It is load-bearing; it is not small. It is the one
#: section that grows with the *staleness of the anchor* rather than with Mark's
#: data — 960 characters against a nine-minute-old brief and **8,835** against a
#: six-day-old review, three ``SINCE_READ_EVENT_LIMIT`` lists all at their cap.
#: Being exempt, it evicted ``sleepHistory`` (3,145) to protect itself (8,835),
#: so the freshest anchor kept the most context and the stalest kept the least —
#: exactly backwards. A delta's oldest entries are its least useful, so these
#: give way first, and never below :data:`SINCE_READ_TRIM_FLOOR` so the section
#: can still answer "has anything changed since".
_SINCE_READ_TRIM_ORDER = (
    "activitiesIngestedSinceRead",
    "newerReadsSinceRead",
    "checkInsSinceRead",
)
SINCE_READ_TRIM_FLOOR = 2

#: Which trimmed sections the coach can fetch back, and with which tool
#: (Batch 257.5).
#:
#: ``omittedForLengthMeaning`` used to end every omission with "say it is not in
#: front of you here". That was the honest sentence while there was nothing to be
#: done about it; with tools it is an apology in place of an action. But the
#: honesty has to survive the change, so this maps the omissions that really are
#: fetchable rather than telling the model to go and get whatever is missing:
#: ``knowledgeBase`` and the oldest trend windows have no tool behind them, and
#: promising a lookup that does not exist would trade a truthful refusal for a
#: failed one.
#:
#: The names are asserted against :data:`~src.services.coach_tools.TOOL_NAMES` by
#: a test. The map lives here rather than in ``coach_tools`` because that module
#: imports this one; this direction keeps the omission labels with the code that
#: produces them.
_FETCHABLE_OMISSIONS = {
    "recentActivities": "get_activities",
    "latestReviews": "get_read",
    "sleepHistory": "get_sleep_nights",
    "planWeeks": "get_planned_workouts",
    "recentMornings": "get_read",
    "sinceThisRead.activitiesIngestedSinceRead(oldest)": "get_activities",
    "sinceThisRead.newerReadsSinceRead(oldest)": "get_read",
    "sinceThisRead.checkInsSinceRead(oldest)": "get_check_ins",
    # The *field* truncations, not just the whole-section drops — and this one is
    # the omission that actually fires. Measured on Mark's real 2026-09-06 block,
    # `omittedForLength` was exactly `['latestReviews.conclusions(truncated)']`
    # and nothing else: `REVIEW_CONCLUSION_MAX_CHARS` cuts a review's conclusion
    # at 900 characters on a block that is otherwise inside budget. It is
    # precisely what `get_read` returns in full, so leaving it unmapped would
    # have shipped a fetch-back mechanism that never fired on the one case it
    # was built for.
    "latestReviews.conclusions(truncated)": "get_read",
    TODAY_CHECK_INS_OMISSION: "get_check_ins",
    # `sinceThisRead.planChangesSinceRead.summary(truncated)` is deliberately
    # absent: plan-action audit rows are `ACTION_AUDIT_TYPES`, which are not in
    # `READABLE_ANALYSIS_TYPES` because they are not reads Mark was ever shown.
    # No tool can fetch them, so that omission keeps the honest refusal.
}

#: Headroom held back from :data:`APP_STATE_CHAR_BUDGET` while trimming.
#:
#: A pre-existing off-by-a-few that Batch 255 found by measuring rather than by
#: reading: ``omittedForLengthMeaning``, the ``omittedForLength`` labels and the
#: ``charBudget`` marker are all written into the block *after* the trim loops
#: finish, so trimming to exactly the budget produced a block a few hundred
#: characters over it — and a correctly-trimmed block then reported itself as
#: ``best_effort_over_budget``. Whole-section drops overshot far enough to hide
#: it; trimming a list to the boundary does not.
_BUDGET_METADATA_RESERVE = 700


@dataclass(frozen=True)
class ChatContext:
    """Everything the coach knows beyond the read itself, assembled at ask-time."""

    app_state: dict[str, Any]
    #: Batch 179.3: today's one live, deliverable bike workout, resolved from the
    #: plan itself rather than from a frozen packet, so the propose affordance is
    #: keyed on what is actually adjustable right now — from any entry point, and
    #: absent when the day is rest, holiday, or already closed out. This replaces
    #: Batch 178's subject-date liveness set, which could only ever *retire* an
    #: affordance the packet had already offered.
    adjustable_workout_id: uuid.UUID | None = None
    #: Batch 264: the interval set that workout actually prescribes, so the coach
    #: negotiates against real numbers rather than inferring them from a title —
    #: and so a change it offers can be checked against what is there. ``None``
    #: when today holds no editable indoor-bike block, which is also the answer to
    #: "may the coach offer a change at all?".
    adjustable_interval_set: IntervalEditorSnapshot | None = None
    #: The version the offer was made against, recorded on the turn so a change
    #: confirmed later can be read back against the row it was composed from.
    adjustable_workout_version: int | None = None
    #: Batch 324: his proposed next plan while it waits for him, read with session ids,
    #: so a change the coach offers is checked against it as it stands. ``None`` when no
    #: draft waits, which is also the answer to "may the coach offer a plan change?".
    proposed_plan: dict[str, Any] | None = None
    #: Batch 416: this morning as the block gives it, with the readings outside his usual
    #: range, so an answer that calls them clear can be caught before he reads it. ``None``
    #: before today's morning is stored.
    this_morning: ThisMorning | None = None


class ChatContextService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def build(
        self,
        player: Profile,
        analysis: Analysis | None,
        *,
        asked_at_utc: datetime,
        origin: CoachOrigin | None = None,
        question: str | None = None,
    ) -> ChatContext:
        """Assemble the conversation's context.

        ``analysis`` is the read the question was asked from, when there is one.
        Batch 179 made it optional: an unanchored question gets the identical
        app-state block with no ``sinceThisRead`` delta — there is no read for
        anything to be *since* — and an ``origin`` note instead.
        """
        local_today = local_date(asked_at_utc, player.timezone)
        origin = origin or CoachOrigin()
        subject_date = (
            analysis.subject_date if analysis is not None else (origin.subject_date or local_today)
        )

        subject_workouts = await self._planned_workouts_on(player.id, subject_date)
        today_workouts = (
            subject_workouts
            if subject_date == local_today
            else await self._planned_workouts_on(player.id, local_today)
        )
        # One holiday lookup answers two questions: whether a proposal has
        # anything to act on, and whether there is a bedroom to review at all.
        holiday_windows = await HolidayPauseService(self.session).get_windows(player)
        inside_holiday = bool(holiday_windows_covering_date(holiday_windows, local_today))
        adjustable_workout = self._adjustable_workout(today_workouts, inside_holiday=inside_holiday)
        adjustable_set = (
            editable_snapshot_for(
                adjustable_workout.structured_workout,
                adjustable_workout.intensity_target,
            )
            if adjustable_workout is not None
            else None
        )

        week_ahead = await TrainingWeekService(self.session).build_window(
            player,
            start_date=local_today,
            end_date=local_today + timedelta(days=WEEK_AHEAD_DAYS - 1),
            subject_date=local_today,
            window_kind="week_ahead_from_today",
            planned_contents=True,
        )
        today_check_ins = await self._check_ins_on(player.id, local_today)
        mornings, delivery_audits = await load_morning_calls(
            self.session, player.id, today=local_today, as_of_utc=asked_at_utc
        )
        todays_brief = await self._todays_brief(player.id, local_today, mornings)
        recent_mornings = build_recent_mornings(
            today=local_today, mornings=mornings, audits=delivery_audits
        )
        trends = await self._trends(player, local_today)
        # Batch 380: the weeks of his plan, six weeks back through the week ahead.
        plan_weeks = await self._plan_weeks(
            player.id,
            local_today - timedelta(days=PLAN_WEEKS_LOOKBACK_DAYS - 1),
            local_today + timedelta(days=WEEK_AHEAD_DAYS - 1),
        )
        reviews = await self._latest_reviews(player.id)
        activities = await self._recent_activities(
            player.id, local_today, player.timezone, asked_at_utc=asked_at_utc
        )
        sleep_rows = await self._sleep_history(player.id, local_today)
        weight_kg, weight_as_of_date = await resolve_effective_weight_kg(
            self.session, player.id, local_today
        )
        vo2max, vo2max_as_of_date = await resolve_effective_vo2max(
            self.session, player.id, local_today
        )
        # One knowledge-base read serves both sections that need it: the
        # thermal thresholds live in ``sleep_protocol``.
        kb_rows = await self._active_knowledge_base(player.id)
        daily_metrics = await self._daily_metrics(
            player, local_today, vo2max=vo2max, vo2max_as_of_date=vo2max_as_of_date
        )
        hrv_floor_history = (
            await self._hrv_floor_history(player.id, local_today, asked_at_utc=asked_at_utc)
            if _asks_about_hrv_floor(question)
            else None
        )
        environment = await self._environment(
            player,
            local_today,
            knowledge_base={row.section: row.content for row in kb_rows},
            last_night=_night_for(sleep_rows, local_today),
            inside_holiday=inside_holiday,
        )
        personal_baselines = await self._personal_baselines(player)
        # Batch 416: the call he is reading, which readings are off, and the move on offer.
        this_morning = await load_this_morning(
            self.session, player, today=local_today, as_of_utc=asked_at_utc
        )
        # Batch 324: the proposed plan as the coach sees it, never the raw draft.
        proposed_plan = await load_waiting_draft(self.session, player.id)

        state: dict[str, Any] = {
            "version": APP_STATE_VERSION,
            "assembledAtUtc": _dt(asked_at_utc),
            "meaning": _state_meaning(anchored=analysis is not None),
            "todayLocalDate": local_today.isoformat(),
            "conversationOpenedFrom": {
                "surface": origin.label,
                "subjectDate": subject_date.isoformat(),
                "meaning": (
                    "Where Mark opened the conversation. Start there if his question is "
                    "open-ended, but the conversation is not limited to it - answer "
                    "whatever he actually asks from anything below."
                ),
            },
            "today": {
                "localDate": local_today.isoformat(),
                "plannedWorkouts": [_planned_workout_state(row) for row in today_workouts],
                "plannedWorkoutsMeaning": TODAY_PLANNED_WORKOUTS_MEANING,
                "bodyMetrics": {
                    "weightKg": weight_kg,
                    "weightAsOfDate": (
                        weight_as_of_date.isoformat() if weight_as_of_date is not None else None
                    ),
                    "weightOnFile": weight_kg is not None,
                    "vo2max": vo2max,
                    "vo2maxAsOfDate": (
                        vo2max_as_of_date.isoformat() if vo2max_as_of_date is not None else None
                    ),
                    "vo2maxOnFile": vo2max is not None,
                    "meaning": (
                        "Effective Garmin body metrics resolved at ask-time using the "
                        "same carry-forward windows as generated reads. As-of dates "
                        "state the source day; missing means no current reading is on file."
                    ),
                },
            },
            "todayCheckIns": {
                "entries": [_check_in_state(row) for row in _bounded_check_ins(today_check_ins)],
                "meaning": (
                    "Everything Mark logged himself today, newest first, present on "
                    "every question rather than only as a delta against a read. An "
                    "empty list means he has not checked in yet today - not that he "
                    "wrote nothing."
                ),
            },
            # Batch 416: small, and what an "all clear" and a recommendation rest on, so it
            # is never dropped for length. ``todaysBrief`` says why there is none yet.
            "thisMorning": this_morning.state if this_morning is not None else None,
            # Batch 355: the symptom answer today's call used, never the bare tap. Small
            # and safety-bearing, so it is never dropped for length.
            "todaysSymptomAnswer": todays_symptom_answer(today=local_today, mornings=mornings),
            # Batch 364: where today's written brief is. Small, and what a no-data
            # morning's answer turns on, so it is never dropped for length either.
            "todaysBrief": todays_brief,
            "weekAhead": week_ahead,
            # Batch 380: which phase of his plan each recent and coming week is.
            "planWeeks": plan_weeks,
            # Batch 289: the week as the mornings left it, beside the week as planned.
            "recentMornings": recent_mornings,
            "trends": trends,
            "latestReviews": reviews,
            "recentActivities": activities,
            "sleepHistory": [_sleep_state(row) for row in sleep_rows],
            # Batch 256: the four the frozen packet used to hold alone. On an
            # anchored question a read's packet may carry its own copy of these
            # under the same names; ``meaning`` on the block already says which
            # record is which, so the duplication reads as current-versus-earlier
            # rather than as a contradiction.
            "knowledgeBase": {
                **chat_knowledge_base_section(kb_rows),
                "meaning": KNOWLEDGE_BASE_MEANING,
            },
            "dailyMetrics": daily_metrics,
            "environment": environment,
            "personalBaselines": personal_baselines,
            "omittedForLength": _field_truncations(latest_reviews=reviews, plan_changes=[]),
        }
        if hrv_floor_history is not None:
            # The question is about this comparison, so safe trims may evict
            # general context before removing its small source-backed answer.
            state["hrvFloorHistory"] = hrv_floor_history
        if analysis is not None:
            state["readSubjectDate"] = subject_date.isoformat()
            state["sinceThisRead"] = await self._since_read(
                player,
                analysis,
                subject_workouts=subject_workouts,
                read_generated_at=analysis.generated_at_utc,
                asked_at_utc=asked_at_utc,
            )
            state["omittedForLength"] = _field_truncations(
                latest_reviews=reviews,
                plan_changes=state["sinceThisRead"]["planChangesSinceRead"],
            )
        if proposed_plan is not None:
            # Never dropped for length: it is bounded by its 13 week lines and its last
            # 20 changes, and it is what a question from the plan builder is about.
            # Batch 341: its characters come on top of the budget, not out of it.
            state["proposedPlan"] = compact_view(proposed_plan)
        if len(today_check_ins) > TODAY_CHECK_IN_LIMIT:
            state.setdefault("omittedForLength", []).append(TODAY_CHECK_INS_OMISSION)
        _apply_char_budget(state)
        return ChatContext(
            app_state=state,
            # Batch 264: a workout the rail would refuse is not adjustable, whatever
            # the plan row says, so the affordance follows the block rather than the
            # bare existence of a bike session.
            adjustable_workout_id=(
                adjustable_workout.id
                if adjustable_workout is not None and adjustable_set is not None
                else None
            ),
            adjustable_interval_set=adjustable_set,
            adjustable_workout_version=(
                adjustable_workout.version if adjustable_workout is not None else None
            ),
            proposed_plan=proposed_plan,
            this_morning=this_morning,
        )

    # -- sections -----------------------------------------------------------

    async def _todays_brief(
        self, user_id: uuid.UUID, today: date, mornings: Sequence[MorningCall]
    ) -> dict[str, Any]:
        """Where today's written brief is, from its status row (Batch 364)."""
        row = await BriefGenerationStatusService(self.session).get(user_id, today)
        called_today = any(call.subject_date == today for call in mornings)
        if row is None:
            state = TODAYS_BRIEF_WRITTEN if called_today else TODAYS_BRIEF_NOT_STARTED
        elif row.status == STATUS_READY:
            state = TODAYS_BRIEF_WRITTEN
        elif row.status == STATUS_GENERATING:
            state = TODAYS_BRIEF_WRITING
        elif row.status == STATUS_FAILED and row.reason in ("inputs", "inputs_provider"):
            state = TODAYS_BRIEF_WAITING_FOR_DATA
        elif row.status == STATUS_FAILED:
            state = TODAYS_BRIEF_DID_NOT_FINISH
        else:
            state = TODAYS_BRIEF_NOT_STARTED
        changed = row.updated_at if row is not None else None
        return {
            "state": state,
            "since": _dt(changed),
            "meaning": TODAYS_BRIEF_MEANING,
        }

    def _adjustable_workout(
        self,
        today_workouts: Sequence[PlannedWorkout],
        *,
        inside_holiday: bool,
    ) -> PlannedWorkout | None:
        """Today's one workout a proposal could act on, from live plan rows.

        Batch 264 returns the row rather than its id: the caller also needs the
        interval set it prescribes, and re-finding the same row to read it would
        be two answers to one question.

        Batch 179.3: the pre-179 gate asked ``analysis_type == "morning"`` as a
        proxy for "there is a live adjustable ride", and read the candidate out
        of a frozen packet. Both are answered properly here — the plan itself
        says whether anything is open, deliverable and a bike session, so the
        affordance appears from any entry point exactly when it can do
        something, and never on a rest day, inside a holiday, or once the ride
        is completed or skipped.

        Batch 256 moved the holiday lookup up to :meth:`build`, which needs the
        same answer for the bedroom review. An explicit holiday window stays
        authoritative even when a stale plan row was never re-versioned, so it
        is still checked against the window rather than inferred from statuses
        (``morning_analysis._rest_day_context``).
        """
        if inside_holiday or not today_workouts:
            return None
        candidates = [
            row
            for row in today_workouts
            if row.status not in _CLOSED_WORKOUT_STATUSES
            and row.structured_workout
            and is_bike_workout_type(row.workout_type)
            # Batch 264: the interval rail only ever uploads indoor sessions, so
            # an outdoor ride was never adjustable from here — the old gate just
            # did not say so until a confirm reached the rail and was refused.
            and is_indoor_bike_workout(row.structured_workout)
        ]
        if not candidates:
            return None
        return candidates[0]

    # -- Batch 256: the four sections every question needs ------------------

    async def _daily_metrics(
        self,
        player: Profile,
        local_today: date,
        *,
        vo2max: float | None,
        vo2max_as_of_date: date | None,
    ) -> dict[str, Any]:
        row = await self._daily_metric_on(player.id, local_today)
        return {
            "today": daily_metric_packet(row, vo2max=vo2max, vo2max_as_of_date=vo2max_as_of_date),
            "meaning": DAILY_METRICS_MEANING,
        }

    async def _hrv_floor_history(
        self, user_id: uuid.UUID, today: date, *, asked_at_utc: datetime
    ) -> dict[str, Any]:
        """Read only observations available before the question was asked."""
        start = today - timedelta(days=7)
        rows = (
            await self.session.execute(
                select(
                    DailyMetric.calendar_date,
                    DailyMetric.phase,
                    DailyMetric.hrv_baseline_low_ms,
                ).where(
                    DailyMetric.user_id == user_id,
                    DailyMetric.calendar_date >= start,
                    DailyMetric.calendar_date <= today,
                    DailyMetric.recorded_at_utc <= asked_at_utc,
                    DailyMetric.created_at <= asked_at_utc,
                    DailyMetric.updated_at <= asked_at_utc,
                )
            )
        ).all()
        return _hrv_floor_history_packet(
            [(day, phase, floor) for day, phase, floor in rows], start=start, end=today
        )

    async def _environment(
        self,
        player: Profile,
        local_today: date,
        *,
        knowledge_base: Mapping[str, Any],
        last_night: Sleep | None,
        inside_holiday: bool,
    ) -> dict[str, Any]:
        """Last night's bedroom, on the same holiday rule the morning read uses.

        Batch 113 (#186): a holiday is "away" for thermal purposes — the bedroom
        is not being slept in, so there is nothing to review. The weather still
        travels, exactly as it does in the morning packet, because it is true
        wherever he is.
        """
        weather = await self._weather_on(player.id, local_today)
        review: dict[str, Any] | None = None
        if not inside_holiday:
            review = thermal_review(
                await self._overnight_temperature_rows(player.id, local_today, player.timezone),
                weather,
                knowledge_base,
                sleep=last_night,
            )
        return {
            **environment_section(thermal_review=review, weather=weather),
            "meaning": ENVIRONMENT_MEANING,
        }

    async def _personal_baselines(self, player: Profile) -> dict[str, Any]:
        return personal_baseline_rows(await self._metric_baselines(player.id))

    async def _since_read(
        self,
        player: Profile,
        analysis: Analysis,
        *,
        subject_workouts: Sequence[PlannedWorkout],
        read_generated_at: datetime,
        asked_at_utc: datetime,
    ) -> dict[str, Any]:
        """What has happened since the read was written.

        This is the half of Mark's report that no wording change could fix: a
        ride completed after the morning brief simply was not in that brief's
        packet, so the chat over it could not see the ride at all.
        """
        activities = await self._activities_ingested_since(
            player.id, read_generated_at, asked_at_utc=asked_at_utc
        )
        check_ins = await self._check_ins_since(player.id, read_generated_at)
        plan_changes = await self._plan_changes_since(player.id, read_generated_at)
        newer_reads = await self._newer_reads(player.id, analysis)
        latest_check_in = await self._latest_check_in_on(player.id, analysis.subject_date)
        packet_check_in_versions = _packet_check_in_versions(analysis.context_packet)
        live_check_in_version = manual_entry_input_version(latest_check_in)
        # Batch 159's notion of which check-in a read reflects, reused rather
        # than restated: the version string is built the same way the
        # regeneration paths build it.
        check_in_newer_than_read = (
            live_check_in_version is not None
            and live_check_in_version not in packet_check_in_versions
        )
        current_closed_subject_workouts = [
            {
                "plannedWorkoutId": str(row.id),
                "title": row.title,
                "workoutType": row.workout_type,
                "status": row.status,
                "meaning": (
                    "Current status of a planned workout on the read's subject date. "
                    "This app state has no workout status-change timestamp, so this "
                    "field is not evidence that the status changed after the read."
                ),
            }
            for row in subject_workouts
            if row.status in _CLOSED_WORKOUT_STATUSES
        ]
        events = (
            bool(activities)
            or bool(check_ins)
            or bool(plan_changes)
            or bool(newer_reads)
            or check_in_newer_than_read
        )
        return {
            "readGeneratedAtUtc": _dt(read_generated_at),
            "readReflectsLatestCheckIn": not check_in_newer_than_read,
            "anythingChangedSinceRead": events,
            "activitiesIngestedSinceRead": activities,
            "checkInsSinceRead": check_ins,
            "planChangesSinceRead": plan_changes,
            "newerReadsSinceRead": newer_reads,
            "subjectDateClosedWorkoutsCurrent": current_closed_subject_workouts,
        }

    async def _trends(self, player: Profile, as_of: date) -> dict[str, Any]:
        windows = await TrendsService(self.session).windows(
            player,
            bucket=TREND_BUCKET,
            as_of=as_of,
            lookback_days=DEFAULT_LOOKBACK_DAYS,
        )
        comparison = compute_year_on_year(
            windows,
            bucket=TREND_BUCKET,
            target_key=window_key(TREND_BUCKET, as_of),
        )
        return {
            "bucket": TREND_BUCKET,
            "meaning": TRENDS_MEANING,
            "recentWindows": [window_json(window) for window in windows[-TREND_WINDOW_COUNT:]],
            "windowsAvailable": len(windows),
            "yearOnYear": year_on_year_json(comparison),
        }

    async def _plan_weeks(self, user_id: uuid.UUID, start: date, end: date) -> dict[str, Any]:
        blocks = await latest_plan_blocks(self.session, user_id, start, end)
        return {
            "columns": list(PLAN_WEEK_COLUMNS),
            "weeks": [plan_week_row(block) for block in blocks],
            "meaning": PLAN_WEEKS_MEANING,
        }

    async def _latest_reviews(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        reviews: list[dict[str, Any]] = []
        for analysis_type, period in (
            (ANALYSIS_TYPE_WEEKLY, "weekly"),
            (ANALYSIS_TYPE_MONTHLY, "monthly"),
        ):
            row = await self.session.scalar(
                select(Analysis)
                .where(Analysis.user_id == user_id, Analysis.analysis_type == analysis_type)
                .order_by(desc(Analysis.subject_date), desc(Analysis.generated_at_utc))
                .limit(1)
            )
            if row is None:
                continue
            reviews.append(
                {
                    "period": period,
                    "periodStartDate": row.subject_date.isoformat(),
                    "generatedAtUtc": _dt(row.generated_at_utc),
                    "conclusions": _truncate(row.output_markdown, REVIEW_CONCLUSION_MAX_CHARS),
                }
            )
        return reviews

    async def _recent_activities(
        self,
        user_id: uuid.UUID,
        as_of: date,
        timezone_name: str,
        *,
        asked_at_utc: datetime,
    ) -> list[dict[str, Any]]:
        start_utc = day_start_utc(as_of - timedelta(days=RECENT_ACTIVITY_DAYS - 1), timezone_name)
        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(
                        Activity.user_id == user_id,
                        Activity.start_utc >= start_utc,
                        Activity.start_utc <= asked_at_utc,
                        Activity.created_at <= asked_at_utc,
                    )
                    .order_by(desc(Activity.start_utc))
                    .limit(RECENT_ACTIVITY_LIMIT)
                )
            )
            .scalars()
            .all()
        )
        return await activity_states_with_previous(
            self.session, user_id, rows, lambda moment: local_date(moment, timezone_name)
        )

    async def _sleep_history(self, user_id: uuid.UUID, as_of: date) -> list[Sleep]:
        """The fortnight of nights, newest first.

        Batch 256 returns rows rather than rendered dicts: the same newest row
        is the sleep window ``thermal_review`` needs, and a second query for the
        night the block is already holding would be a query for nothing.
        """
        rows = (
            (
                await self.session.execute(
                    select(Sleep)
                    .options(without_sleep_raw_payload())
                    .where(
                        Sleep.user_id == user_id,
                        Sleep.calendar_date <= as_of,
                        Sleep.calendar_date > as_of - timedelta(days=SLEEP_HISTORY_NIGHTS),
                    )
                    .order_by(desc(Sleep.calendar_date))
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    # -- row loaders --------------------------------------------------------

    async def _active_knowledge_base(self, user_id: uuid.UUID) -> list[KnowledgeBase]:
        rows = (
            (
                await self.session.execute(
                    select(KnowledgeBase)
                    .where(
                        KnowledgeBase.user_id == user_id,
                        KnowledgeBase.is_active.is_(True),
                        # Batch 324: never the plan builder's draft.
                        KnowledgeBase.section.not_in(MODEL_HIDDEN_SECTIONS),
                    )
                    .order_by(KnowledgeBase.section.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _daily_metric_on(self, user_id: uuid.UUID, day: date) -> DailyMetric | None:
        """The wake observation for a day, preferring the morning row.

        The same ordering the morning read uses (Batch 205): a day can carry a
        morning row and a settled one, and readiness/HRV are wake figures.
        """
        row: DailyMetric | None = await self.session.scalar(
            select(DailyMetric)
            .where(DailyMetric.user_id == user_id, DailyMetric.calendar_date == day)
            .order_by(morning_first_order())
            .limit(1)
        )
        return row

    async def _metric_baselines(self, user_id: uuid.UUID) -> list[MetricBaseline]:
        rows = (
            (
                await self.session.execute(
                    select(MetricBaseline)
                    .where(MetricBaseline.user_id == user_id)
                    .order_by(MetricBaseline.metric_key.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _weather_on(self, user_id: uuid.UUID, day: date) -> WeatherDaily | None:
        row: WeatherDaily | None = await self.session.scalar(
            select(WeatherDaily)
            .where(WeatherDaily.user_id == user_id, WeatherDaily.calendar_date == day)
            .order_by(desc(WeatherDaily.updated_at))
            .limit(1)
        )
        return row

    async def _overnight_temperature_rows(
        self,
        user_id: uuid.UUID,
        day: date,
        timezone_name: str,
    ) -> list[TemperatureReading]:
        # ``day`` is the wake date; the shared bedroom helper takes the date the
        # night *starts* on (Batch 92 #165).
        start_utc, end_utc = night_window(day - timedelta(days=1), _timezone(timezone_name))
        rows = (
            (
                await self.session.execute(
                    select(TemperatureReading)
                    .options(temperature_series_columns())
                    .where(
                        TemperatureReading.user_id == user_id,
                        TemperatureReading.captured_at_utc >= start_utc,
                        TemperatureReading.captured_at_utc < end_utc,
                    )
                    .order_by(TemperatureReading.captured_at_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _planned_workouts_on(
        self,
        user_id: uuid.UUID,
        workout_date: date,
    ) -> list[PlannedWorkout]:
        """Active rows on one date, in plan order.

        A date can carry more than one row — a split day writes the cycle and
        the strength session as ascending versions (`plan_import`, guarded by
        the `(user_id, workout_date, version)` unique constraint) — so these are
        siblings rather than revisions of each other, and ascending version is
        the order Mark's plan actually reads in.
        """
        rows = (
            (
                await self.session.execute(
                    select(PlannedWorkout)
                    .where(
                        PlannedWorkout.user_id == user_id,
                        PlannedWorkout.is_active.is_(True),
                        PlannedWorkout.workout_date == workout_date,
                    )
                    .order_by(PlannedWorkout.version.asc(), PlannedWorkout.id.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _activities_ingested_since(
        self,
        user_id: uuid.UUID,
        since_utc: datetime,
        *,
        asked_at_utc: datetime,
    ) -> list[dict[str, Any]]:
        rows = (
            (
                await self.session.execute(
                    select(Activity)
                    .options(without_activity_raw_summary())
                    .where(
                        Activity.user_id == user_id,
                        Activity.created_at > since_utc,
                        Activity.created_at <= asked_at_utc,
                        Activity.start_utc <= asked_at_utc,
                    )
                    .order_by(desc(Activity.created_at))
                    .limit(SINCE_READ_EVENT_LIMIT)
                )
            )
            .scalars()
            .all()
        )
        return [
            {
                "activityId": str(row.id),
                "title": row.activity_name,
                "activityType": row.activity_type,
                "startUtc": _dt(row.start_utc),
                "ingestedAtUtc": _dt(row.created_at),
                "durationMin": _minutes(row.duration_sec),
                "avgPowerWatts": row.avg_power_watts,
                "normalizedPowerWatts": row.normalized_power_watts,
                "trainingLoad": row.training_load,
            }
            for row in rows
        ]

    async def _check_ins_since(
        self,
        user_id: uuid.UUID,
        since_utc: datetime,
    ) -> list[dict[str, Any]]:
        rows = (
            (
                await self.session.execute(
                    select(ManualEntry)
                    .where(ManualEntry.user_id == user_id, ManualEntry.entry_at_utc > since_utc)
                    .order_by(desc(ManualEntry.entry_at_utc))
                    .limit(SINCE_READ_EVENT_LIMIT)
                )
            )
            .scalars()
            .all()
        )
        return [_check_in_state(row) for row in rows]

    async def _plan_changes_since(
        self,
        user_id: uuid.UUID,
        since_utc: datetime,
    ) -> list[dict[str, Any]]:
        rows = (
            (
                await self.session.execute(
                    select(Analysis)
                    .where(
                        Analysis.user_id == user_id,
                        Analysis.analysis_type.in_(tuple(ACTION_AUDIT_TYPES)),
                        Analysis.generated_at_utc > since_utc,
                    )
                    .order_by(desc(Analysis.generated_at_utc))
                    .limit(SINCE_READ_EVENT_LIMIT)
                )
            )
            .scalars()
            .all()
        )
        return [
            {
                "action": row.analysis_type.removeprefix("workout_"),
                "subjectDate": row.subject_date.isoformat(),
                "generatedAtUtc": _dt(row.generated_at_utc),
                "summary": _truncate(row.output_markdown, 200),
            }
            for row in rows
        ]

    async def _newer_reads(self, user_id: uuid.UUID, analysis: Analysis) -> list[dict[str, Any]]:
        rows = (
            (
                await self.session.execute(
                    select(Analysis)
                    .where(
                        Analysis.user_id == user_id,
                        Analysis.analysis_type.in_(_READ_TYPES),
                        Analysis.generated_at_utc > analysis.generated_at_utc,
                        Analysis.id != analysis.id,
                    )
                    .order_by(desc(Analysis.generated_at_utc))
                    .limit(SINCE_READ_EVENT_LIMIT)
                )
            )
            .scalars()
            .all()
        )
        return [
            {
                "readType": row.analysis_type,
                "subjectDate": row.subject_date.isoformat(),
                "generatedAtUtc": _dt(row.generated_at_utc),
                "verdict": row.verdict,
                "supersedesThisRead": (
                    row.analysis_type == analysis.analysis_type
                    and row.subject_date == analysis.subject_date
                ),
            }
            for row in rows
        ]

    async def _check_ins_on(
        self,
        user_id: uuid.UUID,
        entry_date: date,
    ) -> list[ManualEntry]:
        """Every check-in Mark filed on one day, newest first.

        Not ``_latest_check_in_on``, and Batch 255 shipped that mistake first and
        caught it against production. He files several a day and they carry
        different things: a morning check-in can hold a sleep-onset correction, a
        snack and the bedroom setup, and a workout check-in minutes later only a
        bare "feel". Taking the latest returned the
        emptier of the two and dropped everything the question was about — and
        the earlier one also predates that morning's brief, so the
        ``sinceThisRead`` delta could not have supplied it either.
        """
        rows = (
            (
                await self.session.execute(
                    select(ManualEntry)
                    .where(ManualEntry.user_id == user_id, ManualEntry.entry_date == entry_date)
                    .order_by(desc(ManualEntry.entry_at_utc))
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _latest_check_in_on(
        self,
        user_id: uuid.UUID,
        entry_date: date,
    ) -> ManualEntry | None:
        entry: ManualEntry | None = await self.session.scalar(
            select(ManualEntry)
            .where(ManualEntry.user_id == user_id, ManualEntry.entry_date == entry_date)
            .order_by(desc(ManualEntry.entry_at_utc))
            .limit(1)
        )
        return entry


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _bounded_check_ins(rows: list[ManualEntry]) -> list[ManualEntry]:
    """Today's newest check-ins up to the limit, always with the day's first one.

    ``rows`` arrive newest first, so the morning entry is the last; the entries
    left out are named in ``omittedForLength`` and fetchable with ``get_check_ins``.
    """
    if len(rows) <= TODAY_CHECK_IN_LIMIT:
        return rows
    return [*rows[: TODAY_CHECK_IN_LIMIT - 1], rows[-1]]


def _plan_view_chars(state: dict[str, Any]) -> int:
    """The characters ``proposedPlan`` adds to the block, or 0 when no draft waits."""
    if not state.get("proposedPlan"):
        return 0
    without = {key: value for key, value in state.items() if key != "proposedPlan"}
    return app_state_length(state) - app_state_length(without)


def _apply_char_budget(state: dict[str, Any]) -> None:
    """Shrink the block to :data:`APP_STATE_CHAR_BUDGET`, naming what went.

    An omission that looked like an absence would recreate exactly the failure
    this batch removes, so every drop is recorded in ``omittedForLength``.

    Order matters, and Batch 255 changed it. ``sinceThisRead``'s lists go first
    because they are the only part of the block sized by *how stale the anchor
    is* rather than by how much Mark has done — so leaving them exempt meant a
    stale anchor bought its own bulk by evicting the sleep, session and review
    history the question was usually about.
    """
    omitted: list[str] = list(state.get("omittedForLength", []))
    # Batch 341 (AI329-04): the plan view joined every chat while a draft waited
    # (Batch 324), never dropped and outside Batch 289's sizing, so a busy day plus
    # the view (about 62,300 characters) lost recentActivities on every answer, the
    # regime 255 and 289 removed. Its characters are allowed on top of the budget.
    budget = APP_STATE_CHAR_BUDGET + _plan_view_chars(state)
    target = budget - _BUDGET_METADATA_RESERVE

    # Batch 255: the staleness-driven section gives way before the data-driven
    # ones. Lists arrive newest-first, so the oldest entry is the last.
    since_read = state.get("sinceThisRead") or {}
    for field in _SINCE_READ_TRIM_ORDER:
        entries = since_read.get(field)
        if not isinstance(entries, list):
            continue
        while app_state_length(state) > target and len(entries) > SINCE_READ_TRIM_FLOOR:
            entries.pop()
            label = f"sinceThisRead.{field}(oldest)"
            if label not in omitted:
                omitted.append(label)

    for section in _DROP_ORDER:
        if app_state_length(state) <= target:
            break
        if not state.get(section):
            continue
        if section == "recentActivities":
            # Batch 344: the 10 Oct question evicts the full activity list. Keep
            # one recent ride and, when different, one with a prior-workout match
            # before releasing that list. This is small enough to survive the
            # budget while preserving the comparison the question is about.
            rides = [row for row in state[section] if row.get("activityType") in BIKE_TYPES]
            selected = rides[:1]
            selected.extend(row for row in rides[1:] if row.get("previousSameWorkout") is not None)
            if selected:
                state["recentRideComparisons"] = selected[:2]
        # Emptied, never deleted: an absent key would read as "no such data",
        # which is the failure this whole mechanism exists to prevent. Batch 256
        # put a dict section (``knowledgeBase``) in this list, so the empty
        # container has to match the shape that was there.
        state[section] = [] if isinstance(state[section], list) else {}
        omitted.append(section)
    trend_windows = state.get("trends", {}).get("recentWindows", [])
    while app_state_length(state) > target and len(trend_windows) > 1:
        trend_windows.pop(0)
        if "trends.recentWindows(oldest)" not in omitted:
            omitted.append("trends.recentWindows(oldest)")
    if omitted:
        state["omittedForLength"] = omitted
        fetchable = {
            label: _FETCHABLE_OMISSIONS[label] for label in omitted if label in _FETCHABLE_OMISSIONS
        }
        state["omittedForLengthMeaning"] = (
            "Trimmed to fit the prompt, not absent from the app. Fetch items with a "
            "named lookup. For others, say they are not in front of you here, not "
            "that they do not exist."
        )
        if fetchable:
            state["omittedForLengthFetchWith"] = fetchable
    if app_state_length(state) > budget:
        state["charBudget"] = {
            "budgetChars": budget,
            "actualChars": app_state_length(state),
            "status": "best_effort_over_budget",
            "meaning": (
                "The app-state block is still over its target after all safe trims. "
                "Treat the budget as best-effort and trust named omissions over absence."
            ),
        }
        logger.warning(
            "chat app-state exceeded char budget after trims",
            extra={
                "budget_chars": budget,
                "actual_chars": app_state_length(state),
                "omitted_for_length": omitted,
            },
        )


def personal_baseline_rows(baselines: Iterable[MetricBaseline]) -> dict[str, Any]:
    """His usual and usual range for every measure that has one, in the order he reads them.

    The figures the brief prints (``brief_app_sections.printed``), so the two never differ by
    a rounding. The mean is left out: he never reads it, and beside his usual it is a second
    answer to the same question.
    """

    bands = baseline_band_packet(baselines)
    return {
        "columns": list(PERSONAL_BASELINE_COLUMNS),
        "rows": [
            [
                f"{band['label']} ({_BASELINE_UNITS[key]})"
                if key in _BASELINE_UNITS
                else band["label"],
                _figure(key, band["median"]),
                _figure(key, band["lowerQuartile"]),
                _figure(key, band["upperQuartile"]),
                band["sampleCount"],
            ]
            for key in in_reading_order(bands)
            if (band := bands[key])
        ],
        "fromDate": min((band["windowStartDate"] for band in bands.values()), default=None),
        "toDate": max((band["windowEndDate"] for band in bands.values()), default=None),
        "meaning": PERSONAL_BASELINES_MEANING,
    }


def _figure(key: str, value: float | int | None) -> float | int | None:
    shown = printed(key, value)
    return int(shown) if shown is not None and shown.is_integer() else shown


def _state_meaning(*, anchored: bool) -> str:
    base = "State of the app right now, assembled when this question was asked. "
    if anchored:
        return base + (
            "The read alongside it is the app's frozen earlier record; where the two "
            "differ, this block is the app's latest record. Neither is independent "
            "proof of what Mark's body or own device showed."
        )
    return base + (
        "There is no earlier read behind this question, so this block is everything "
        "you have and all of it is current."
    )


def app_state_length(state: dict[str, Any]) -> int:
    return len(app_state_json(state))


def app_state_json(state: dict[str, Any]) -> str:
    # Batch 383: compact separators. The default ", " and ": " were about 3,400
    # characters of the block and carried nothing; the model reads the same JSON.
    return json.dumps(state, ensure_ascii=True, sort_keys=True, default=str, separators=(",", ":"))


def _packet_check_in_versions(context_packet: Any) -> frozenset[str]:
    """Check-in versions a read's packet already reflects.

    The morning packet carries a ``manualEntries`` list; the post-session
    packets carry a single ``postRideCheckIn``-style node. Both stamp
    ``entryAtUtc`` in the same format
    :func:`analysis_currentness.manual_entry_input_version` produces, so one
    comparison covers every read type.
    """
    if not isinstance(context_packet, dict):
        return frozenset()
    versions: set[str] = set()
    for value in context_packet.values():
        candidates = value if isinstance(value, list) else [value]
        for candidate in candidates:
            if isinstance(candidate, dict):
                entry_at = candidate.get("entryAtUtc")
                if isinstance(entry_at, str):
                    versions.add(entry_at)
    return frozenset(versions)


def _night_for(sleep_rows: Sequence[Sleep], day: date) -> Sleep | None:
    """Last night's sleep row, or ``None`` when Garmin has not written one.

    The history is newest-first, so this is a check on the head rather than a
    scan — and it must be a check: without it a two-day-old night would be
    handed to ``thermal_review`` as though it were the window last night's
    readings fell in.
    """
    if sleep_rows and sleep_rows[0].calendar_date == day:
        return sleep_rows[0]
    return None


def _planned_workout_state(row: PlannedWorkout) -> dict[str, Any]:
    state: dict[str, Any] = {
        "id": str(row.id),
        "workoutDate": row.workout_date.isoformat(),
        "title": row.title,
        "workoutType": row.workout_type,
        "status": row.status,
        "plannedDurationMin": row.planned_duration_min,
        "intensityTarget": row.intensity_target,
        "isLive": row.status not in _CLOSED_WORKOUT_STATUSES,
    }
    # Batch 349: the session as prescribed, which the block used to drop.
    if (contents := session_contents(row)) is not None:
        state["contents"] = contents
    return state


def _activity_state(row: Activity, timezone_name: str) -> dict[str, Any]:
    """The shared shape, with this module's timezone conversion bound in."""
    return _activity_state_shape(row, lambda moment: local_date(moment, timezone_name))


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + TRUNCATED_SUFFIX


def _field_truncations(
    *,
    latest_reviews: Sequence[Mapping[str, Any]],
    plan_changes: Sequence[Mapping[str, Any]],
) -> list[str]:
    omitted: list[str] = []
    if any(_is_truncated(row.get("conclusions")) for row in latest_reviews):
        omitted.append("latestReviews.conclusions(truncated)")
    if any(_is_truncated(row.get("summary")) for row in plan_changes):
        omitted.append("sinceThisRead.planChangesSinceRead.summary(truncated)")
    return omitted


def _is_truncated(value: Any) -> bool:
    return isinstance(value, str) and value.endswith(TRUNCATED_SUFFIX)


def _dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat() + ("" if value.tzinfo is not None else "Z")


def local_date(value: datetime, timezone_name: str) -> date:
    return value.replace(tzinfo=UTC).astimezone(_timezone(timezone_name)).date()


def day_start_utc(day: date, timezone_name: str) -> datetime:
    return (
        datetime.combine(day, time.min, tzinfo=_timezone(timezone_name))
        .astimezone(UTC)
        .replace(tzinfo=None)
    )


def _timezone(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")

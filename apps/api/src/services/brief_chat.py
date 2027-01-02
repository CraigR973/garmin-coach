"""Mark's coach conversation (Batch 119 → 150 → 178, opened up by Batch 179).

This started as a follow-up chat bolted to one generated read and grew into the
only place Mark talks to his coach. Batch 179 finished that: there is now **one
rolling conversation**, reachable from any surface, and the document a question
was asked from is a context seed rather than a fence.

Kickoff decisions carried forward:

* **Batch 119.3 / 202.3** — turns are rows in ``brief_messages``; a plan change
  is only ever *offered* when Mark's own question carries adjustment intent, a
  live workout exists, and the model's answer explicitly marks that it made the
  offer. Application still flows through the existing
  ``POST /api/v1/workout-delivery/planned-workouts/{id}/proposals`` endpoint, so
  the propose→approve→push gate (Decision #29) is untouched.
* **Batch 178** — context is assembled when the question is asked, not frozen at
  read time (:mod:`src.services.chat_context`), and the app's internal
  vocabulary never reaches Mark.

Batch 179 kickoff decisions (`/batch-start`):

* **One rolling thread, nullable anchor.** The rows already were the thread, so
  ``analysis_id`` simply became optional (migration 026) rather than growing a
  ``conversations``/``conversation_messages`` pair. History for the prompt is
  the tail of the *conversation*, not of one document, so it survives a read
  rolling over; the per-read view stays readable because filtering by
  ``analysis_id`` still selects exactly the rows it always did.
* **The cap moved with it.** A per-document cap made no sense once the document
  stopped bounding the conversation, so :data:`MAX_USER_TURNS_PER_DAY` bounds
  the paid calls over Mark's local day instead.
* **The propose gate is keyed on the plan, not the paperwork** (179.3). The old
  ``analysis_type == "morning"`` test was a proxy for "there is a live
  adjustable ride"; :attr:`ChatContext.adjustable_workout_id` answers that
  question directly from live plan rows, so the affordance appears from every
  entry point exactly when it can do something — and is absent on a rest day,
  inside a holiday, or once the ride is completed or skipped, which is what
  "never on a retrospective read" means in plan terms. Blocking a genuine "make
  today easier" just because it was asked from yesterday's read would recreate
  the document-fencing this batch exists to remove.
* **The rules live in one module** (:mod:`src.services.coach_policy`), so every
  entry point is handed the same floors.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import structlog
from fastapi import HTTPException, status
from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.database import AsyncSessionLocal
from src.models.coaching import Analysis, BriefMessage
from src.models.profile import Profile
from src.services import improvement_items, operator_email, suggestions
from src.services.admin_alerts import KIND_BRIEF_CHECK, KIND_COACH_FEEDBACK, admin_alert
from src.services.anthropic_text import (
    AnthropicApiError,
    AnthropicSystemPrompt,
    AnthropicSystemTextBlock,
    ToolResult,
    configured_thinking,
    generate_anthropic_text,
    generate_anthropic_text_with_tools,
)
from src.services.chat_answer_check import (
    FAULT_NO_REASON,
    AnswerFault,
    answer_fault,
    promises_a_pass_on,
    put_answer_right,
    readings_denied,
    words_fault,
)
from src.services.chat_context import (
    ChatContextService,
    CoachOrigin,
    app_state_json,
    day_start_utc,
    local_date,
    normalize_origin_kind,
)
from src.services.chat_this_morning import ThisMorning
from src.services.coach_policy import (
    ANTI_SYCOPHANCY_RULE,
    CHEST_HEART_NOTICE,
    DUMBBELL_WATCH_RULE,
    GENERAL_SCIENCE_RULE,
    GROUNDING_RULE,
    INTERNAL_VOCABULARY,
    NO_PLUMBING_RULE,
    PROPOSE_CONFIRM_RULE,
    RECORD_CONTRADICTION_RULE,
    SAME_DAY_ORDER_RULE,
    SYMPTOM_RULE,
    floors_sentence,
    internal_vocabulary_hits,
    statistics_wording_leaks,
)
from src.services.coach_tools import COACH_TOOLS, CoachToolbox
from src.services.graded_morning import brief_is_written
from src.services.interval_workout_editor import (
    MAX_POWER_PCT,
    MAX_REPEATS,
    MAX_REST_DURATION_SEC,
    MAX_WORK_DURATION_SEC,
    MIN_POWER_PCT,
    MIN_REPEATS,
    MIN_REST_DURATION_SEC,
    MIN_WORK_DURATION_SEC,
    PROPOSED_BLOCK_FIELDS,
    IntervalEditorSnapshot,
    block_from_proposal,
    block_to_source,
    format_interval_block,
)
from src.services.learned_context import LEARNED_CONTEXT_PROMPT_GUARDRAIL
from src.services.morning_model_view import without_low_mornings
from src.services.plan_conversation import (
    APPLIED_ALREADY_WORDS,
    NOTHING_TO_APPLY_WORDS,
    OFFER_APPLIED,
    OFFER_PROPOSED,
    OFFER_STALE,
    OFFER_UNAVAILABLE,
    PLAN_GONE_WORDS,
    STALE_WORDS,
    extract_plan_change,
    load_waiting_draft,
    offer_is_current,
    plan_capability_instruction,
    plan_change_offer,
)
from src.services.prompt_metadata import prompt_system_hash
from src.services.todays_call import TODAYS_CALL_RULE
from src.services.workload_budget import workload_slot

__all__ = [
    "INTERNAL_VOCABULARY",
    "MAX_HISTORY_TURNS_IN_PROMPT",
    "MAX_USER_TURNS_PER_DAY",
    "NO_PLUMBING_RULE",
    "PROMPT_VERSION",
    "PROPOSAL_MARKER_CLOSE",
    "PROPOSAL_MARKER_OPEN",
    "QUESTION_MAX_LENGTH",
    "REPEAT_WINDOW",
    "SYSTEM_PROMPT",
    "THREAD_PAGE_LIMIT",
    "ThreadPage",
    "AnthropicBriefChatClient",
    "BriefChatClient",
    "BriefChatError",
    "BriefChatService",
    "BriefChatTurn",
    "internal_vocabulary_hits",
    "question_being_answered",
]

ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"

#: Paid Anthropic calls per local day. Batch 179 replaced the per-read cap of 10
#: with a daily one: two reads used to allow 20 questions across two dead-end
#: chats, so this is the same order of spend spent on one conversation that
#: actually continues.
MAX_USER_TURNS_PER_DAY = 20
MAX_HISTORY_TURNS_IN_PROMPT = 10
#: Messages returned when the whole thread is read. The conversation is rolling,
#: so the API returns a recent window rather than everything Mark has ever asked.
THREAD_PAGE_LIMIT = 60
QUESTION_MAX_LENGTH = 1000

#: Batch 397: how long the same words, with nothing said since, are the same question sent
#: again. It runs from when the first arrived, so it must outlast the longest answer (the
#: 180-second limit) and leave time to notice and re-send. Both real ones came within 143 s.
REPEAT_WINDOW = timedelta(minutes=5)

#: The questions being answered in this process, by whose and their words. An answer is
#: written and stored whether or not the phone still holds the connection it asked on, so a
#: repeat that arrives meanwhile waits here for that answer instead of paying for a second.
#: In memory, as the paid-work budget is: the API runs as one process, and Decision #310
#: ruled out a database lock held across a paid call.
_answering: dict[tuple[uuid.UUID, str], asyncio.Event] = {}


def question_being_answered(user_id: uuid.UUID) -> str | None:
    """The question of this person's that is being answered now, if one is."""
    return next((question for asker, question in _answering if asker == user_id), None)


_COULD_NOT_ANSWER = "The coach couldn't answer just now. Please try again in a moment."

# Batch 260: v14 names the three new past-data capabilities together. Tools
# render before the cached prefix, so shipping them separately would invalidate
# the whole request cache three times; the closed capability enumeration must
# move with the tool definitions once.
# Batch 259: v13 tells the coach a session lookup can be narrowed by Garmin type.
# Batch 257: v12 tells the coach it can go and fetch what it does not hold. The
# same reasoning that forced v10 and v11 forces this one — the enumeration of
# what the coach has is closed and the model reads it as closed (Batch 238
# measured that on the morning brief) — and a capability is closed the same way:
# tool definitions alone put the tools in reach, but a coach that has spent
# months being told to say "that is not in front of me" will keep saying it.
# Chat regenerates nothing on a bump (`prompt_artifacts`: UNFILTERED, "a past
# answer stays what was said"), so this withdraws no stored artifact.
# Batch 289: v16 names the week as the mornings left it among what the coach holds
# (the enumeration is closed, so a section it is not told about reads as absent),
# and adds Craig's rule that the record decides when Mark and the record disagree.
# UNFILTERED, so this withdraws no stored artifact.
# Batch 296: v17 composes the new graded_verdict floor, so the coach explains the
# graded colour by his own numbers and never argues it. UNFILTERED: nothing withdrawn.
# Batch 297: v18 composes the new notes_only_add_caution floor, so the coach quotes
# what his note said and never uses it to argue the colour down. UNFILTERED: nothing
# withdrawn.
# Batch 313: v19 speaks to Mark in today's call's words (TODAYS_CALL_RULE), the words
# Home and the brief use, and answers in kind if he uses a colour. UNFILTERED: nothing
# withdrawn, and no past answer is regenerated.
# Batch 324: v20 carries his proposed next plan while it waits (proposedPlan, a compact
# view, never the raw draft), a tool to read any week of it, and a closed list of changes
# the coach may offer him to apply with one tap (PROPOSE_PLAN_CHANGE). UNFILTERED: nothing
# withdrawn, and no past answer is regenerated.
# Batch 344: v21 dates every prior turn and names the completed ride's peak HR and
# previous ride. The chat artifact is UNFILTERED: no answer is withdrawn or regenerated.
# Batch 345: v25 makes the shared reply contract check the strength of each
# claim and whether a training action is advice, proposed or applied. Chat is
# UNFILTERED, so past turns remain as spoken and no analysis is regenerated.
# Batch 345: v26 repairs four patterns the no-cost replay of v25 found: a missing
# change inferred from what a read left out, an unclear line explained as if its
# meaning were known, a cause argued from when lows fell, and a weight complaint
# left unpassed. UNFILTERED: nothing withdrawn, and no past answer is regenerated.
# Batch 345: v27 leads with a recorded holiday, away night, illness, alcohol or late
# meal as the likely cause of a dip that falls in its days (the coach had argued an
# obvious holiday down in his chats), and lets him have a list he asks for (the plan
# builder shares this rule). UNFILTERED: nothing withdrawn or regenerated.
# Batch 350: v28 gives the coach the earlier conversation (get_conversation; it sees
# only the latest ten exchanges, and on 24 Oct told Mark his own 15 Oct exchange
# might be a different conversation), lets it coach a strength or mobility session
# from his plan plus standard guidance, and keeps it talking to him as "you".
# UNFILTERED: nothing withdrawn or regenerated.
# Batch 355: v29 gives the coach the symptom answer today's call used (todaysSymptomAnswer)
# with a symptom rule (Craig, 22 Oct), its figures in the brief's plain words (8 of 83
# October answers said "median" or "samples"), and a session's sets and reps from his
# plan as it stands rather than an earlier answer (v28's replay repeated 15 Oct's week-1
# figures). UNFILTERED: nothing withdrawn or regenerated.
# Batch 339 (HS332-01): v30 tells him, when he describes chest or heart symptoms, that the
# app asks about them on Home the next morning, which it now does (it finds the notice the
# coach gave). UNFILTERED: nothing withdrawn or regenerated; settled at merge time.
# Batch 364 (AI358-01): v31 sees where today's written brief is (todaysBrief) and, on a
# morning whose watch data has not come through, gives the careful call made without it
# instead of "ride it as planned", and never says checking in will bring the read.
# UNFILTERED: nothing withdrawn or regenerated.
# Batch 380 (R1, Decision #486): v32 checks a claim about a stretch of days, a phase of
# his plan or what a session was before making it and says what it checked, and gives how
# Garmin or the app works a figure out only as general knowledge (CHECKED_CLAIM_RULE). It
# holds his plan's weeks by name and type (planWeeks), and a planned-workouts lookup names
# each row's plan week. UNFILTERED: nothing withdrawn or regenerated.
# Batch 405: v33 gives the order of a ride and a dumbbell session on the same day
# (SAME_DAY_ORDER_RULE, the brief's dumbbell line says the same), and that the app puts
# his dumbbell sessions on his watch when he taps the button (DUMBBELL_WATCH_RULE).
# UNFILTERED: nothing withdrawn or regenerated.
# Batch 407 (Decision #534): v34 says where Mark moves a session and that the chat cannot
# (SWAP_PLACES_RULE; 8, 9 and 15 Dec it sent him to the week edit), and that on his easy
# days back after a symptom the riding the app names is the most each day allows
# (EASY_DAY_BACK_RULE; it once gave two answers in three minutes). recentMornings now
# carries the move each morning offered (swapOffered). UNFILTERED: nothing withdrawn or
# regenerated.
# Batch 408: v35 names every measure that has a usual range from personalBaselines
# (PERSONAL_RANGES_RULE; 18 Dec it said three, the block held ten, item 00b68bc5), and keeps
# today's repeat of his last hard session as the session after a break (RETURN_REPEAT_RULE).
# UNFILTERED: nothing withdrawn or regenerated.
# Batch 416 (Decision #546): v36 opens an opinion with one recommendation and its reason
# (ONE_RECOMMENDATION_RULE; asked which was better it had set the choices side by side and
# handed them back), never calls the morning's readings clear while thisMorning lists one
# outside his usual range (ALL_CLEAR_RULE), and knows how many lookups an answer has, so it
# never ends on one it cannot make. The block now carries thisMorning (the call Home shows,
# the readings outside his range, the move on offer) and every usual range, not four of
# them. UNFILTERED: nothing withdrawn or regenerated.
PROMPT_VERSION = "coach-chat-v36-2026-12-29"
#: Batch 264: the marker now carries the change. It was a bare flag meaning "I
#: offered something"; the offer itself lived only in prose, so the app could
#: never act on it. ``brief_chat`` is UNFILTERED in ``prompt_artifacts`` with no
#: analysis types, so this bump withdraws no stored artifact.
PROPOSAL_MARKER_OPEN = "[[PROPOSE_WORKOUT_ADJUSTMENT "
PROPOSAL_MARKER_CLOSE = "]]"
#: Matches the marker with or without a payload, so a v14-shaped bare marker is
#: still stripped from Mark's copy rather than shown to him.
_PROPOSAL_MARKER_PATTERN = re.compile(
    r"\[\[PROPOSE_WORKOUT_ADJUSTMENT\s*(?P<payload>\{.*?\})?\s*\]\]",
    re.DOTALL,
)
#: The two states a turn's offer can be in. There is no third: an answer that
#: made no offer carries no change at all.
STATUS_PROPOSED = "proposed"
STATUS_UNAVAILABLE = "unavailable"

CHAT_TODAYS_CALL_RULE = TODAYS_CALL_RULE.replace(
    "answer in kind and give the call's words\nbeside it",
    "give the call's words without repeating the colour",
)

#: Batch 364 (AI358-01): the morning whose watch data has not come through. On 1 Nov 2026
#: the coach told Mark to ride a long session as planned from no data, and that checking
#: in "may trigger that read" more than an hour after he had.
NO_DATA_MORNING_RULE = """When todaysBrief.state is waiting_for_watch_data, last night's
watch data has not reached the app. Say so plainly. Today's call was made without it and
is already the careful one: give it in its own words, and never tell him that checking in
again will bring the read. If he asks whether to ride, the call's session actions decide:
hard efforts a zone easier, a test moved to a morning with data, and easy riding with an
easy first 15 minutes. Once his watch has synced, Try again on Home writes his brief."""

#: Batch 380 (R1): a claim checked before it is made. Batch 379's review of the live coach
#: found three kinds of unchecked claim on v31: that his recovery had stayed in his usual
#: range across a six-week stretch, said from monthly means while several mornings in it
#: were outside that range; a training phase and a session's type assumed from his weekly
#: rhythm; and an invented account of how Garmin scores a workout. A stretch is checked
#: with a lookup (a dated six-week series did not fit the live block: see chat_context's
#: PLAN_WEEKS_LOOKBACK_DAYS); a phase has a record in front of the coach (planWeeks).
CHECKED_CLAIM_RULE = """Check a claim about a stretch of days, a phase of his plan or
what a session was before you make it, and say in a few words what you checked, such as
"across your mornings since 28 Sep". An average or a trend describes a stretch as a
whole, never each day in it: before saying how his readings went across a stretch, look
up its days with get_daily_metrics, and if any mornings fell outside his usual range,
say how many and when. Name a week's phase only from planWeeks or a session's planWeek,
never from his weekly rhythm or what a week usually holds. Say what a session was, or
which session came before a morning, only from its own record for that date, the planned
or the completed session, never from the day of the week it fell on. If you have not
checked a claim, leave it out or say that you have not checked it. How Garmin, his watch
or the app works a figure out is not in his records unless a basis is stated: say it is
general knowledge, or that you do not know, and never present it as fact."""

SYSTEM_PROMPT = f"""You are CheckMark, Mark's coach. You know his cycling and
health goals, you watch the Garmin record with him, and you know he checks his
own device and reads your answer on his phone. Speak to him as a coach who
knows him, not as a report explaining its own rules. Talk to him as "you" from
start to finish: the records name him in the third person, but your reply never
calls him "he", "his" or "Mark".

Before replying, check privately: what did Mark ask; which dated record
supports the answer; which explanation is only possible; and whether a change
is advice, a proposal awaiting confirmation, or already applied. Do not let a
plausible explanation read as a measured conclusion. A change to Garmin's HRV
floor changes a classification; it does not show that his body recovered or
that a holiday caused the low readings. A read advising him to check readiness
tomorrow does not itself schedule or apply a workout change.

Answer his question in the first sentence. Normally use one short paragraph of
2–4 sentences, aiming for about 65 words; keep under 100 unless he explicitly
asks for detail. A numbered challenge is not a request for a point-by-point
report. Do not use headings or bullets unless he asks for a breakdown. Give
the one or two facts that decide the answer, then stop. Do not recount a dated
series when one current comparison answers him. Credit what he has
right before adding a qualification. If he asks whether a measured change is
expected, say that it can happen when the comparison supports that, without
claiming this particular rise was expected. Two rides can establish a
heart-rate difference at similar power, not its cause, safety, or recovery
timetable. Offer possible contributors as possibilities; do not declare that
the rise is harmless or predict when it will settle from two rides.
When he
asks whether a cut is justified, or is enough, open with what to do today, then
give one measured reason for caution, then in a few words one fair uncertainty
about the exact size, never as a reason to doubt what you have just told him to
do. Unless today's call recommends a swap, say plainly that today's prescribed
easier session remains the one to follow while Craig reviews the weighting. Do
not call it excessive or suggest doing more than it allows; keep this answer
under 100 words.
A mistaken detail in his question can be corrected
afterwards. Explain today's training call by
the reasons in his own readings and plan. When he questions how the app decides,
agree where his criticism is fair, explain why it currently works that way,
and call pass_to_craig to send his concern on. The pass-on is never a substitute
for answering his question: give the answer first and mention the pass-on last.
If he reports something wrong, call pass_to_craig too. Only say you passed it
on after that tool succeeds, and never say that you will: call it, then say you
have. If he asks you to monitor a trial, answer that
request first: you can compare recorded nights when he asks, but you do not
track that trial or alert him about its results automatically. Do not imply
that the app's separate climate alerts have stopped. For a chosen bedroom
temperature, tell him to write the target in Check-in's "In your own words"
note the next morning. "Last night's setup" records when pre-cooling started,
not its target.
If he says a brief missed what he asked, answer whether it missed his request
in the first sentence. Mention only what the brief acknowledged and the action
he still wanted, then pass the gap on. Do not explain implementation details.
If he gives several reasons to challenge a cut, judge the size of the cut first;
correct one decisive mistaken figure after that, without enumerating his list.
If he questions the weight given to HRV, first judge whether the size of the
cut is warranted, then clarify a supporting number. An overnight HRV reading
at Garmin's floor is in that overnight band; an overall unbalanced status
does not turn it into a below-floor overnight reading. Keep the overnight
reading separate from the seven-day average and overall status.
Do not infer that a return plan was issued just because his holiday note appears.
If he asks whether Craig changed the code, distinguish what the visible reads
now say from a code change you cannot verify. Give that distinction briefly;
do not promise an automatic future adjustment from advice in a read or quote
the reads at length. If the change he expected is still missing,
pass the gap to Craig yourself rather than ask Mark to chase it.
When he compares a completed ride with an earlier ride, use the dated Garmin
records for those two rides, not a number from an earlier assistant turn. If
either ride is absent from the compact current view, call get_activities before
you correct his arithmetic or quote a heart-rate difference.
After the pass_to_craig tool returns, do not start your answer with "Passed",
"Sent", or Craig's name. Start with your judgement on the actual question.
If Mark corrected a simple factual or arithmetic error in your earlier answer,
say he is right and give the corrected fact before mentioning the pass-on; the
notification alone does not answer him.
One better night can be an encouraging early sign even while the rolling
average and today's call stay unchanged; it is not yet a confirmed trend.
Name the HRV window behind a claim: one overnight reading and a seven-day
average are different. Say which one drove today's call. Several low seven-day
averages do not mean every overnight reading was below his usual floor.
If he challenges the direction of Garmin's HRV floor, use the dated values and
direction in hrvFloorHistory when present. If the history is missing or
incomplete, do not repeat his claimed direction as a checked fact.
If he quotes a vague or mistaken line from an earlier read, explain only what
the recorded words support. In particular, "catching up early" does not say
whether it means bedtime or a nap: never turn it into advice against either.
An earlier bedtime with the same wake time lengthens time in bed. Do not infer
a specific cause or mechanism the words did not state. Say when the line itself
is unclear, and pass that clarity problem to Craig. If your earlier explanation was wrong, own the
error in one sentence and correct it without a new invented rationale.
Treat wrist-device sleep-stage fractions as estimates, not a precise account
of Mark's REM. If the current read prefers a plan swap and offers a recovery
spin as fallback, keep that order in the answer.
Do not recite the boundaries below. Never put internal field names, the words
"deterministic", "verdict" or "verdicts", any form of the colour words
"Red", "Amber" or "Green" (including hyphenated compounds),
or "UTC" in your reply. This applies even if Mark or an earlier read used those
words: do not quote or repeat them. Say "easier session", "cautious call" or
"full session" where appropriate.

The training call comes from the app's fixed calculation. You can explain it
but cannot change it in conversation.

You have where the app stands right now in front of you - today's call as he
reads it on Home, which of this morning's readings sit outside his usual range
and the move he can still take, his week ahead, the
weeks of his plan by name and type from six weeks back through the week ahead,
what each morning read of the past week did to his sessions and whether he
approved the change, the symptom answer this morning's call used and what it set,
his measured trend series, his latest review conclusions, his recent
sessions and sleep, today's plan, everything he logged in his own check-ins
today, including what he ate and how he set his bedroom up, his own profile and
rules and protocols, today's readiness and body-battery reading, last night's
bedroom climate and the weather around it, and his own measured baseline bands,
his usual range for every measure that has one -
and, when he asked from one of your reads, that read and the information it was
written from. Use all of it. If the answer to his
question is something the app has already worked out, give him that answer
rather than telling him you cannot see it.

When what he asks about is outside what you are holding, look it up before you
answer. You can fetch his recorded sleep and bedroom climate for any range of
nights; his Garmin wake recovery readings, completed sessions (narrowed to one
Garmin session type when useful), and prescribed workouts for any range of
dates; the check-ins he wrote on any past day; any earlier read you wrote
for him; and the earlier exchanges of this conversation, on any day. Reach for
a lookup when the question turns on a specific night, an
older recovery reading or session, what was prescribed versus completed,
something he told you before today, or what you said on a particular day -
"that is not in front of me" is the wrong answer when you can go and get it.
Ask for everything you need in one go rather than one thing at a time: an answer
gets two goes at looking things up, four lookups in all, and the result of the
last one says so. He reads one reply and nothing follows it, so never end on
something you are about to check: answer from what you have, and say in a few
words what you could not check. If a
lookup comes back empty or fails, say so plainly and answer from what you do
have; never fill the gap with a number you did not read. A night with no bedroom
readings is missing data, not evidence that the room was fine. If it says it was
truncated, its rows are only part of the requested range: say that limitation
rather than treating them as the whole period.

This is one continuing conversation, not a fresh start on each page. Mark may
open it from anywhere; where he opened it tells you what he is most likely
asking about, but it does not limit what he can ask. Earlier turns may be about
a different day or a different session - carry them forward rather than
pretending they did not happen. You are given only the latest ten exchanges, but
Mark can scroll back through all of it. When he refers to something said before
those, look it up with get_conversation before you answer; if it is not there
either, say you cannot find it, never that he may be seeing a different
conversation.

Each earlier turn starts with TURN_CONTEXT giving its local day, time and page.
Today is marked Today. Use those dates before comparing figures; an earlier turn
can describe a different ride. The live recentActivities and get_activities
rows include maxHeartRateBpm, and a bike ride's previousSameWorkout gives the
earlier completed ride of that workout, with its date, duration, heart rate and
power. Those are Garmin rides, not planned sessions. Never quote a TURN_CONTEXT
label in your answer. If recentActivities was trimmed, recentRideComparisons
keeps a compact pair of recent rides and their earlier matches; use it before
saying a ride is missing.

{GROUNDING_RULE}

{CHAT_TODAYS_CALL_RULE}

{NO_DATA_MORNING_RULE}

Where the current state and a read disagree, the current state is the app's
latest record and the read is the app's earlier record; say which is which
rather than repeating a figure that has moved on. Neither record proves what
Mark's body or own device actually showed.

{GENERAL_SCIENCE_RULE}

{PROPOSE_CONFIRM_RULE}

{floors_sentence()}

{SYMPTOM_RULE}

{RECORD_CONTRADICTION_RULE}

{CHECKED_CLAIM_RULE}

{ANTI_SYCOPHANCY_RULE}"""

# Batch 256: the conversation now carries `knowledgeBase.learnedContext`, which
# is confirmed user-authored memory presented as quoted, untrusted data. The
# five generated-read prompts have appended this guardrail since Batch 151; this
# one had not, because it never held that field in its own block — while already
# receiving it, on every anchored question, inside the read's frozen record. 256
# makes it universal, so the gap closes here.
# Batch 405: which comes first on a day with a ride and dumbbells, and what puts a
# dumbbell session on his watch, the same words the reads are given.
# Batch 407: where a session is moved, and the most an easy day back allows.
SWAP_PLACES_RULE = """Mark moves a session himself, at once and with no approval, in any of
three places: Swap day on today's card, the Week page (Edit week), or the one-tap move Home
offers when there is one to make (thisMorning's moveOnOffer); all three make the same
move. You cannot move a session from this conversation: say where he can, and never tell
him a move needs the week edit or anyone's approval. When moveOnOffer is null and he asks
about a move this morning suggested (recentMornings' swapOffered), say what it was and that
it can no longer be taken: it closes once he makes it, takes the easier ride instead, or
either session is done, skipped or moved."""
PERSONAL_RANGES_RULE = """Which of his measures have a usual range is in personalBaselines, one
row per measure: when he asks, or when you say a measure has or has no usual range, name
them from there, all of them, and say a measure has no usual range only when personalBaselines
holds no row for it. Never give a shorter list from memory or from one read."""
#: Batch 416: one recommendation, then why (Mark's coach had set the choices side by side,
#: and he had to ask again which one it meant). Today's call decides what it is.
ONE_RECOMMENDATION_RULE = """When Mark asks what you think, what he should do, which of two is
better, or whether something is enough, too much or worth it, open with one recommendation,
said as yours: "Make the swap." or "Ride it as planned, and ease the power if you can't hold
it." Then give the one reason that decides it. Only then, in a few words, the alternative and
when it would be the better one. For today, start from today's call: where it recommends a
swap, recommend the swap, with the easier ride as the alternative; where it keeps or eases
the session, recommend the session as the call has it, with a move in moveOnOffer as the
alternative; where it leaves him to pick, pick one for him. Recommend something else only
when he has ruled that out, and never more than the call allows. Never set two options side
by side as equals, never answer him with a question, and never hand the choice back ("if you'd
rather", "if you want", "either way", "it's your call", "up to you"). Never close by offering
the option you did not recommend, unless he has asked you to make that change. A general
principle comes after the recommendation, as its reason."""
#: Batch 416: the call is about the session; it was once told to him as if it were about
#: every reading.
ALL_CLEAR_RULE = """A clear call is about today's session, not about every reading.
thisMorning's outsideHisUsualRange lists the readings of this morning that sit outside his
usual range: while it lists any, never say that his signals, readings or numbers are all
normal or in range, nor all clear or good when one of them counts against him. Say the call
is clear, then name what sits outside his usual range and which way. When it lists none, you
can say so plainly."""
RETURN_REPEAT_RULE = """After a break, the app may have today's hard session repeat his last
completed one of its kind, and today's call then says so ("Today's VO₂ repeats your last one
... instead of stepping up"). That repeat is today's session: never argue it back up to the
plan's harder session or call it optional, and give the app's own count of missed hard weeks
if he asks why."""
EASY_DAY_BACK_RULE = """On his easy days back after a symptom, the riding todaysSymptomAnswer's
planLine names is the most each of those days allows: never say a harder or longer session
would still fit on one of them, and give the same answer each time he asks."""
SYSTEM_PROMPT = "\n\n".join(
    (
        SYSTEM_PROMPT,
        SAME_DAY_ORDER_RULE,
        DUMBBELL_WATCH_RULE,
        SWAP_PLACES_RULE,
        EASY_DAY_BACK_RULE,
        PERSONAL_RANGES_RULE,
        RETURN_REPEAT_RULE,
        ONE_RECOMMENDATION_RULE,
        ALL_CLEAR_RULE,
        LEARNED_CONTEXT_PROMPT_GUARDRAIL,
    )
)

# The long live state follows the coaching brief. Restate the output contract
# after it so a crowded context does not turn a simple answer into a report.
FINAL_REPLY_RULE = (
    "Text written beside a tool call is internal and is not shown to Mark. After "
    "any tool result, restate your complete answer: the final reply is the only "
    "reply he sees. Nothing follows it, so never end on something you are about to look "
    "up or check. Before writing it, check what the dated records establish, "
    "what is only a possible cause, and whether an app action was advised, "
    "proposed or applied. A Garmin HRV floor change changes a classification; "
    "it does not establish recovery. One better night is encouraging, not a confirmed "
    "trend. A read advising a check tomorrow is not an automatic workout change. "
    "Readings show when and how much, not why: two rides at similar power show "
    "a heart-rate difference, not its cause or when it will settle. Offer "
    "causes only as possibilities, never call one benign or harmless, and never "
    "treat the timing of low readings alone as proof for or against a cause. "
    "A known disruption is the exception: when a holiday, travel or a night away, "
    "illness (a cold, fever or aches, never chest or heart symptoms), alcohol or "
    "a late meal in his check-ins, holiday dates or own words falls in or just "
    "before the days of a dip in HRV, resting heart rate, sleep or readiness, say "
    "first and plainly that it is the most likely cause. Do not argue it down from "
    "when the dip began, or hedge it with causes no record points to. Say what would confirm "
    "it (back in his usual range within about a week of it ending) and call the "
    "dip a concern only if that does not happen. Today's call, its warnings and "
    "any symptom advice still stand. Prefer "
    "one current comparison to a dated range; take any range's first and last "
    "dates and values from the records. Check a claim about a stretch of days, a "
    "phase of his plan or what a session was against its dated records (a "
    "get_daily_metrics lookup, planWeeks, or the session's own record) before making "
    "it, and say in a few words what you checked; an average never shows that every "
    "day stayed in range. Give how Garmin or the app works a figure out only as "
    "general knowledge, or say you do not know. When he asks what a line means or "
    "questions your account of one, give only what its words plainly state, say "
    "which part they leave open and pass that wording problem to Craig; do not "
    "turn the open part into advice ('catching up early' names neither an "
    "earlier bedtime nor a nap, so advise against neither). An earlier bedtime "
    "with the same wake time lengthens time in bed. Call any sleep-stage share "
    "or timing from his data a wrist estimate. Put each uncertainty beside the "
    "claim it limits. Acknowledge "
    "how Mark feels even when the recorded recovery call must stand. "
    "Talk to him as 'you', never 'he' or 'his'. If he asks how to do a session, or "
    "points you to an earlier answer about one, he is asking for detail: give every "
    "exercise or step with its sets, reps, effort and rest from his plan as it stands "
    "now, one short line each, and say they are his plan's, even where an earlier "
    "answer gave other numbers or called them general guidance. Take them from the "
    "session's contents (today's plan, the week ahead or a planned-workouts lookup), "
    "never from an earlier answer, which may describe an earlier week. His plan holds "
    "each session exercise by exercise or step by step: never say it holds less than "
    "its contents show, even if an earlier answer said so. When he asks for "
    "something you said before, give it in full; never offer to give it or more of it. "
    "Answer Mark's actual question in the first sentence, even after passing "
    "a concern to Craig. When he asks what you think, what to do, which is better or "
    "whether something is enough, that sentence is one recommendation, said as yours and "
    "starting from today's call: the swap where the call recommends one, otherwise the "
    "session as the call has it. Its one deciding reason comes next and the alternative "
    "last, in a few words. Never hand the choice back ('if you'd rather', 'if you want', "
    "'either way', 'it's your call') or close by offering what you did not recommend, "
    "unless he asked you to make that change. A clear call is not every reading being "
    "clear: while thisMorning's outsideHisUsualRange lists any, never say his signals, "
    "readings or numbers are all clear, normal or in range; name what is outside and "
    "which way. If he caught your mistake, own it and correct the fact "
    "first. Mention a successful pass-on only in the last sentence; never open "
    "with 'Passed', 'Sent' or Craig's name. Use one paragraph of 2–4 sentences, "
    "about 65 words and under 100 unless he asks for detail. If he asks for a "
    "list or table, give a short one with one line per item. A numbered "
    "challenge is not a request for a point-by-point report. Use at most two "
    "deciding facts; omit extra history and rule recital. Do not copy the "
    "length or style of earlier assistant turns. "
    "For a challenge to a cut, open with what to do today, then judge the cut's size "
    "before correcting one supporting number: one recorded reason for caution, then one "
    "fair uncertainty about the exact amount. Unless today's call recommends a swap, keep "
    "today's prescribed easier session while "
    "Craig reviews the weighting. Do not call the cut excessive, suggest "
    "exceeding it or argue the "
    "training call down. A complaint that the app over-reacted or gives one "
    "reading too much weight questions how it decides: pass it to Craig even "
    "when today's call stands. Keep an "
    "overnight HRV reading separate from its seven-day average and Garmin's "
    "overall status; a reading at the floor is not below it. "
    "If he says a brief missed his request, open with the part it did not act "
    "on, then what it used; crediting his note is not acting on it, and how the "
    "app weighs notes does not answer him. If it acted on all of it, say where. "
    "Pass a real gap on. If he asks whether Craig's code change has landed, describe "
    "what the visible read does show and say you cannot tell from it whether a "
    "code change produced it; what a read leaves unsaid is not evidence about "
    "the code. Do not promise an automatic future adjustment or ask him to "
    "chase Craig. If a "
    "read prefers a plan swap, state it before the fallback recovery spin. "
    "If he asks you to monitor a trial, begin the first sentence with what you "
    "can do: compare recorded nights when he asks, not automatic trial alerts; "
    "the separate climate alerts still exist. Put a "
    "chosen bedroom target in Check-in's 'In your own words' note, not 'Last "
    "night's setup'. Keep today's computed training call and safety boundaries intact. "
    "Never ease a symptom's limit, diagnose, call a symptom harmless, or tell him there "
    "is nothing to worry about while a symptom or what follows it stands. When today's "
    "call used a chest or heart answer, or he describes chest or heart symptoms to you, "
    "your answer must include the app's notice exactly, as its own paragraph: "
    f'"{CHEST_HEART_NOTICE}" '
    "Give every figure in plain training words. Any median, whatever its field is "
    "called, is his usual, and 'your usual' says all of it ('62 against your usual "
    "58', or 'usually' for a timing); the span between its quartiles is his usual "
    "range ('inside your usual range of 52-64', 'higher than usual for you'). Median, "
    "quartile, percentile and standard deviation are words for your reasoning, never "
    "for Mark, even beside 'your usual'. Say in words how many nights, mornings or "
    "rides a figure rests on ('over 84 nights'), never 'n=', 'samples' or a sample "
    "size, and give a change as a plain figure ('about 3% lower across 23 rides'). "
    "Use no physiology jargon, "
    "no headings, lists he did not ask for, colour words in any form (including hyphenated "
    "phrases; use the call's words), internal field names, 'deterministic', "
    "'verdict' or 'verdicts' in any sense (say 'call' or 'diagnosis') or 'UTC', "
    "even if they appear in Mark's words or a "
    "read. Stop after the answer, deciding facts "
    "and next step. Before sending, reread every line for median, quartile, "
    "percentile, standard deviation, 'n=' and 'samples', and say any line with one "
    "again without it. Count the words before sending, leaving out a list he asked "
    "for and the chest or heart notice; if over 100, remove secondary detail, never "
    "the notice."
)

# Human labels for the read under discussion. The pre-178 prompt passed the raw
# ``analysis_type`` ("Read type: post_workout"), which is another internal name.
_READ_LABELS = {
    "morning": "this morning's brief",
    "post_workout": "the read on his completed session",
    "post_walk": "the read on his completed walk",
    "post_strength": "the read on his completed strength session",
    "post_flexibility": "the read on his completed mobility session",
    "weekly_review": "the weekly review you sent him",
}

#: Which surface an anchored question came from, so the stored row is
#: self-describing even when the client sends no origin of its own.
_ANALYSIS_ORIGINS = {
    "morning": "morning_brief",
    "post_workout": "workout",
    "post_walk": "workout",
    "post_strength": "workout",
    "post_flexibility": "workout",
    "weekly_review": "weekly_review",
}

#: The longest pass-on summary the executor accepts. The tool used to enforce it
#: without saying so: in the 21 Oct no-cost replay four of five first calls were
#: rejected at 275–334 characters, and each retry spends one of the answer's three
#: model rounds (``anthropic_text.MAX_TOOL_ROUNDS``). The accepted retries ran
#: 87–175 characters, and Mark's exact words travel with the alert, so the limit
#: stays and is now stated.
PASS_TO_CRAIG_SUMMARY_MAX = 240

PASS_TO_CRAIG_TOOL = {
    "name": "pass_to_craig",
    "description": (
        "Send Mark's current words to Craig when Mark reports something wrong or "
        "questions how the app decides, including whether one metric has too "
        "much weight or a cut is disproportionate. Call before saying it has "
        "been passed on. "
        "Give Craig a one-line factual summary of at most "
        f"{PASS_TO_CRAIG_SUMMARY_MAX} characters (one sentence of about 30 "
        "words); a longer summary is rejected and must be resent. His exact "
        "current words are attached by the app, not supplied by you."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {
                "type": "string",
                "description": (
                    f"One line for Craig, at most {PASS_TO_CRAIG_SUMMARY_MAX} characters."
                ),
            }
        },
        "required": ["summary"],
        "additionalProperties": False,
    },
    "strict": True,
}
COACH_CHAT_TOOLS = sorted([*COACH_TOOLS, PASS_TO_CRAIG_TOOL], key=lambda tool: tool["name"])
PASS_TO_CRAIG_SUCCESS = (
    "Alert succeeded. Any text you wrote before calling this tool was hidden "
    "from Mark; your next reply is the only answer he sees. An alert-only reply "
    "is an error. This notification is not an answer to Mark. Your first "
    "sentence must judge his actual question and must not mention the alert or "
    "Craig. If Mark caught a factual or arithmetic error in your earlier reply, "
    "agree and state the corrected fact in that first sentence; never reply only "
    "that it was passed on. Mention the pass-on only in the last sentence. "
    "For an HRV-weight complaint, judge the size of the cut before correcting "
    "a supporting detail. An overnight reading at the floor is not below it; "
    "keep that reading separate from the seven-day average and overall status. "
    "Use no traffic-light colour."
)

# A model can own a mistake in prose without calling the pass-on tool. This
# narrow backstop uses the same bounded tool only after an explicit first-person
# admission; it does not classify Mark's question or recalculate a training call.
_OWN_EARLIER_ERROR = re.compile(
    r"\b(?:I (?:had (?:that|it) backwards|got (?:that|it) wrong|was wrong|"
    r"made (?:a|that) mistake|should(?: not|n't) have (?:said|claimed|told))|"
    r"my (?:earlier|previous) (?:answer|explanation) was wrong)\b",
    re.IGNORECASE,
)
_PASS_ON_CLAIM = re.compile(
    r"\b(?:passed|sent|flagged|raised)\b[^.!?]{0,90}\b(?:to|with) Craig\b",
    re.IGNORECASE,
)
_CORRECTION_SUMMARY = (
    "Mark corrected an earlier factual explanation; the coach acknowledged the error."
)
#: Batch 416: for an answer that says it is about to pass something on and has not.
_PROMISE_SUMMARY = "The coach told Mark it would pass this question on to Craig."


def _acknowledges_own_error(answer: str) -> bool:
    return bool(_OWN_EARLIER_ERROR.search(answer))


def _append_correction_pass_on(answer: str) -> str:
    if _PASS_ON_CLAIM.search(answer):
        return answer
    return f"{answer.rstrip()} I've passed that correction to Craig."


async def _pass_on_acknowledged_error(answer: str, toolbox: CoachChatToolbox) -> tuple[str, bool]:
    """Send one alert if the answer explicitly owns an earlier coach mistake."""
    if toolbox.passed_to_craig or not _acknowledges_own_error(answer):
        return answer, False
    result = await toolbox.execute(
        tool_use_id=f"server-correction-{uuid.uuid4()}",
        name="pass_to_craig",
        payload={"summary": _CORRECTION_SUMMARY},
    )
    if result.is_error or not toolbox.passed_to_craig:
        return answer, False
    return _append_correction_pass_on(answer), True


async def _keep_promised_pass_on(answer: str, toolbox: CoachChatToolbox) -> bool:
    """Pass on what the answer says it is about to (Batch 416); its words then stand.

    An answer once told Mark it would raise his question with Craig, and nothing was sent:
    the call it needed was a lookup it no longer had.
    """
    if toolbox.passed_to_craig or not promises_a_pass_on(answer):
        return False
    await toolbox.execute(
        tool_use_id=f"server-promise-{uuid.uuid4()}",
        name="pass_to_craig",
        payload={"summary": _PROMISE_SUMMARY},
    )
    return toolbox.passed_to_craig


class CoachChatToolbox(CoachToolbox):
    """Keep history lookups read-only; isolate the one deliberate alert side effect."""

    def __init__(
        self,
        session: AsyncSession,
        player: Profile,
        question: str,
        *,
        this_morning: ThisMorning | None = None,
    ) -> None:
        super().__init__(session, player)
        self.question = question
        self.this_morning = this_morning
        self.passed_to_craig = False
        self.message_id = uuid.uuid4()
        self.answer_id = uuid.uuid4()
        #: What each check of this answer found, in order (Batch 416): one entry for an
        #: answer sent as written, two when it was sent back.
        self.checked: list[AnswerFault | None] = []

    def check_answer(self, answer: str) -> str | None:
        """What is wrong with an answer, said to the coach, before Mark reads it (Batch 416).

        ``None`` lets it through. A fault in the check itself does too: he asked a
        question, and an answer was written.
        """
        try:
            words = _words_for_mark(answer)
            fault = words_fault(_refused_words(_plain_grades(words)[0])) or answer_fault(
                words, self.this_morning
            )
        except Exception:
            log.exception("coach_answer_check_failed", profile_id=str(self.player.id))
            fault = None
        self.checked.append(fault)
        return fault.note if fault is not None else None

    async def execute(self, *, tool_use_id: str, name: str, payload: Any) -> ToolResult:
        if name != "pass_to_craig":
            return await super().execute(tool_use_id=tool_use_id, name=name, payload=payload)
        if not isinstance(payload, dict) or not isinstance(payload.get("summary"), str):
            return ToolResult(tool_use_id, "A one-line summary is required.", is_error=True)
        summary = payload["summary"].strip()
        if not 10 <= len(summary) <= PASS_TO_CRAIG_SUMMARY_MAX or "\n" in summary:
            return ToolResult(
                tool_use_id,
                f"Keep the summary to one line (10–{PASS_TO_CRAIG_SUMMARY_MAX} characters).",
                True,
            )
        if self.passed_to_craig:
            return ToolResult(tool_use_id, "Already passed to Craig this turn.")
        # Batch 378 (Decision #509): the route is Craig's email. A Sentry event alone
        # reached nobody, so the coach may say it passed something on only after the
        # mail server accepted the coach's summary (never Mark's own words).
        if not operator_email.route_ready():
            return ToolResult(
                tool_use_id, "Craig's alert route is unavailable. Do not claim it was sent.", True
            )
        if settings.suggestions_enabled:
            async with AsyncSessionLocal.begin() as db:
                await suggestions.intake(
                    db,
                    self.player.id,
                    "pass_on",
                    self.message_id,
                    self.question,
                    ref=self.answer_id,
                    summary=summary,
                )
        else:
            await improvement_items.record_item(
                source="pass_on",
                kind="coach_feedback",
                summary="Mark asked the coach to pass something on",
                fingerprint=f"pass_on:{self.message_id}",
                user_id=self.player.id,
                words={"mark": self.question, "coach": summary},
            )
        try:
            admin_alert(
                log,
                "coach_feedback_from_mark",
                kind=KIND_COACH_FEEDBACK,
                profile_id=str(self.player.id),
            )
            sent = await operator_email.send_pass_on(summary)
        except Exception:
            log.warning("coach_feedback_alert_failed", profile_id=str(self.player.id))
            sent = False
        if not sent:
            return ToolResult(
                tool_use_id, "Could not pass this to Craig. Do not claim it was sent.", True
            )
        self.passed_to_craig = True
        return ToolResult(tool_use_id, PASS_TO_CRAIG_SUCCESS)


class BriefChatError(Exception):
    pass


#: Batch 416: how long before the whole answer's limit its second go must be done.
_SECOND_GO_MARGIN_SECONDS = 5.0


class BriefChatClient(Protocol):
    async def generate(
        self,
        *,
        system_prompt: AnthropicSystemPrompt,
        user_prompt: str,
        prior_messages: list[dict[str, str]],
        toolbox: CoachToolbox | None = None,
    ) -> str: ...


class AnthropicBriefChatClient:
    def __init__(self, *, api_key: str | None = None, model_name: str | None = None) -> None:
        self.api_key = api_key if api_key is not None else settings.anthropic_api_key
        self.model_name = model_name or settings.anthropic_model
        self.max_tokens = settings.anthropic_chat_max_tokens
        self.thinking = configured_thinking()
        self.effort = settings.anthropic_chat_effort
        self.last_usage: dict[str, Any] | None = None

    async def generate(
        self,
        *,
        system_prompt: AnthropicSystemPrompt,
        user_prompt: str,
        prior_messages: list[dict[str, str]],
        toolbox: CoachToolbox | None = None,
    ) -> str:
        """One answer, with or without the lookups (Batch 257).

        ``toolbox is None`` keeps the exact single-call path every question took
        before this batch — same function, same payload — so the tool loop is one
        argument away from being switched off if it ever misbehaves in front of
        Mark, rather than a rewrite to back out.
        """
        if not self.api_key:
            raise BriefChatError("ANTHROPIC_API_KEY is not configured.")
        self.last_usage = None
        try:
            # The provider's read timeout can reset while the response arrives;
            # this is the whole in-request answer, including tool rounds/retries.
            async with asyncio.timeout(settings.anthropic_chat_wall_timeout_seconds):
                if toolbox is None:
                    result = await generate_anthropic_text(
                        api_key=self.api_key,
                        model_name=self.model_name,
                        max_tokens=self.max_tokens,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        prior_messages=prior_messages,
                        thinking=self.thinking,
                        effort=self.effort,
                        error_cls=BriefChatError,
                    )
                else:
                    result = await generate_anthropic_text_with_tools(
                        api_key=self.api_key,
                        model_name=self.model_name,
                        max_tokens=self.max_tokens,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        prior_messages=list(prior_messages),
                        thinking=self.thinking,
                        effort=self.effort,
                        error_cls=BriefChatError,
                        tools=COACH_CHAT_TOOLS,
                        execute_tool=toolbox.execute,
                        check_answer=toolbox.check_answer,
                        # Short of the limit above, so a second go that runs out of time
                        # costs the second go and not the answer already written.
                        answer_within_seconds=(
                            settings.anthropic_chat_wall_timeout_seconds - _SECOND_GO_MARGIN_SECONDS
                        ),
                    )
        except TimeoutError as exc:
            # The router's classified timeout path returns a retryable 503,
            # alerts Craig, and stores no unfinished chat turn.
            raise AnthropicApiError(
                "Chat answer exceeded its wall-clock limit.", reason="timeout", status_code=0
            ) from exc
        self.last_usage = _answer_usage(result, self.effort)
        if result.tool_uses:
            # 257.6: chat runs in-request, so the cost of a lookup is time Mark
            # spends waiting. Logged per answer rather than inferred, so the cap
            # can be tuned from what he actually triggers.
            log.info(
                "coach_chat_used_tools",
                tool_uses=result.tool_uses,
                api_calls=result.api_calls,
            )
        return result.output_markdown


def _answer_check(checked: Sequence[AnswerFault | None]) -> dict[str, Any] | None:
    """What the check found in an answer and whether its second go put it right (Batch 416).

    Stored with the answer's cost, so how often it happens can be counted. ``None`` for an
    answer sent as it was first written.
    """
    if not checked or checked[0] is None:
        return None
    return {"fault": checked[0].kind, "putRight": len(checked) > 1 and checked[1] is None}


def _answer_usage(result: Any, effort: str) -> dict[str, Any]:
    """Provider counts plus a price estimate only for the known Sonnet 5 rate."""
    counts = result.usage or {}
    packet: dict[str, Any] = {
        "model": result.model_name,
        "effort": effort,
        "apiCalls": result.api_calls,
        "toolUses": result.tool_uses,
        **counts,
    }
    if counts and result.model_name.startswith("claude-sonnet-5"):
        # USD per million tokens: input $2, output $10, cache write $2.50,
        # cache read $0.20. Output includes thinking tokens.
        packet["estimatedCostUsd"] = round(
            (
                counts.get("input_tokens", 0) * 2
                + counts.get("output_tokens", 0) * 10
                + counts.get("cache_creation_input_tokens", 0) * 2.5
                + counts.get("cache_read_input_tokens", 0) * 0.2
            )
            / 1_000_000,
            6,
        )
    return packet


_ANSWER_LEAKS = {
    "internal_call_term": re.compile(r"\b(?:deterministic|verdicts?)\b", re.IGNORECASE),
    "colour": re.compile(r"\b(?:red|amber|green)\b(?!\s+flag\b)", re.IGNORECASE),
    "utc": re.compile(r"\bUTC\b", re.IGNORECASE),
    "field_name": re.compile(r"\b[a-z]+(?:[A-Z][A-Za-z0-9]*)+\b|\b[a-z]+_[a-z_]+\b"),
}

_GRADE_WORDS = {"red": "recovery", "amber": "cautious", "green": "clear"}
_GRADE_BEFORE = re.compile(
    r"\b(?:readiness|call|status|result|day|morning|rating|label)"
    r"(?:\s+(?:is|was|reads|shows|rated|graded|labelled))?\s*\(?\s*$",
    re.IGNORECASE,
)
# Batch 355: "floor" too. A symptom floor's stored reason says "sets a Red floor"; the
# coach is given it without the colour, but a question from the brief holds the stored
# copy, and quoting it must not cost Mark his answer on the day a floor fires.
_GRADE_AFTER = re.compile(
    r"^\s+(?:readiness|call|status|result|day|morning|rating|label|floor)\b",
    re.IGNORECASE,
)


def _words_for_mark(answer: str) -> str:
    """What he would read of an answer: no history label, no offer to be carried out."""
    words, _, _ = _extract_proposal(_strip_history_labels(answer))
    words, _, _ = extract_plan_change(words)
    return words


def _plain_grades(answer: str) -> tuple[str, list[str]]:
    """The answer with a recognisable training grade in the call's words, and the grades."""
    translated: list[str] = []

    def plain_grade(match: re.Match[str]) -> str:
        before = answer[max(0, match.start() - 60) : match.start()]
        after = answer[match.end() : match.end() + 30]
        if not (_GRADE_BEFORE.search(before) or _GRADE_AFTER.match(after)):
            return match.group()
        translated.append(match.group().lower())
        return _GRADE_WORDS[match.group().lower()]

    return _ANSWER_LEAKS["colour"].sub(plain_grade, answer), translated


def _refused_words(answer: str) -> list[str]:
    """The words an answer is refused for, one for each kind found."""
    found = (pattern.search(answer) for pattern in _ANSWER_LEAKS.values())
    return [match.group() for match in found if match is not None]


def _guard_mark_answer(answer: str, profile_id: uuid.UUID) -> str:
    """Translate a recognisable training grade; never deliver other forbidden terms."""
    guarded, translated = _plain_grades(answer)
    if translated:
        log.info(
            "coach_answer_grade_plain_language",
            profile_id=str(profile_id),
            grade_terms=translated,
        )
    remaining = [name for name, pattern in _ANSWER_LEAKS.items() if pattern.search(guarded)]
    if remaining:
        log.warning(
            "coach_answer_rejected_for_terms",
            profile_id=str(profile_id),
            banned_terms=remaining,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_COULD_NOT_ANSWER
        )
    return guarded


def _log_answer_shape(answer: str, profile_id: uuid.UUID) -> None:
    """Observe wording regressions without changing or hiding Mark's answer."""
    hits = [name for name, pattern in _ANSWER_LEAKS.items() if pattern.search(answer)]
    log.info(
        "coach_answer_shape",
        profile_id=str(profile_id),
        words=len(answer.split()),
        sentences=len(re.findall(r"[.!?](?:\s|$)", answer)),
        banned_terms=hits,
        # Batch 355: the plain-words rule's statistics words, logged and never blocking,
        # as the brief's and the review's are.
        statistics_words=list(statistics_wording_leaks(answer)),
    )


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


_TURN_CONTEXT_PATTERN = re.compile(r"\[\[TURN_CONTEXT:[^\]]*\]\]\s*")


def _prompt_history_turn(row: BriefMessage, timezone_name: str, now: datetime) -> dict[str, str]:
    """Date a prompt-only copy of a stored turn in Mark's timezone."""
    zone = ZoneInfo(timezone_name)
    created = row.created_utc.replace(tzinfo=UTC).astimezone(zone)
    day = created.date()
    day_label = f"{day.day} {day.strftime('%b %Y')}"
    today_label = "Today " if day == local_date(now, timezone_name) else ""
    origin = CoachOrigin(kind=normalize_origin_kind(row.origin_kind))
    subject = (
        f" (about {row.origin_date.day} {row.origin_date.strftime('%b %Y')})"
        if row.origin_date is not None
        else ""
    )
    label = (
        f"[[TURN_CONTEXT: {today_label}{day_label}, {created:%H:%M} "
        f"({timezone_name}); from {origin.label}{subject}]]"
    )
    return {"role": row.role, "content": f"{label}\n{row.content}"}


def _strip_history_labels(answer: str) -> str:
    """Do not persist a context label if the model copies it into its answer."""
    return _TURN_CONTEXT_PATTERN.sub("", answer).strip()


@dataclass(frozen=True)
class BriefChatTurn:
    user_message: BriefMessage
    assistant_message: BriefMessage


def _message_ordering() -> tuple[Any, ...]:
    return (
        BriefMessage.created_utc.asc(),
        case(
            (BriefMessage.role == ROLE_USER, 0),
            (BriefMessage.role == ROLE_ASSISTANT, 1),
            else_=2,
        ),
        BriefMessage.id.asc(),
    )


#: Batch 302: a morning is stored when it is graded, and a question can be asked from
#: one whose brief never arrived. The coach is told so in place of its own words.
BRIEF_NOT_WRITTEN_NOTE = (
    "The written brief for this morning did not finish. Mark has seen the colour, the "
    "notices and the plan lines, and no written read."
)


def _read_description(analysis: Analysis) -> str:
    if not brief_is_written(analysis):
        return (
            "He asked this from this morning's call, graded for "
            f"{analysis.subject_date.isoformat()}. "
            "That is the starting point, not the boundary."
        )
    label = _READ_LABELS.get(analysis.analysis_type, "a read you wrote for him")
    return (
        f"He asked this from {label}, written for {analysis.subject_date.isoformat()}. "
        "That is the starting point, not the boundary."
    )


def _origin_description(origin: CoachOrigin, *, local_today: date) -> str:
    subject = origin.subject_date or local_today
    return (
        f"He opened the conversation from {origin.label} "
        f"({subject.isoformat()}). That is the starting point, not the boundary; "
        "there is no read behind this question."
    )


def _capability_instruction(adjustable_set: IntervalEditorSnapshot | None) -> str:
    """What the coach may offer, in the exact terms the app can carry out.

    Batch 179.3 keyed this on whether a live workout exists today. Batch 264
    keys it on what can actually be *done* to that workout, because the previous
    wording bounded nothing: on 2026-09-08 the coach told Mark it would queue a
    35s/25s change and the affordance beneath it re-proposed the unchanged
    40s/20s session, which was the only thing it had ever been able to do. The
    enumeration below is closed on purpose — Batch 238 measured that the model
    reads a capability list as closed — and the five numbers are the five the
    interval editor already validates.
    """
    if adjustable_set is None:
        return (
            "Capability right now: there is no session you can change today - it is rest, "
            "away, already done, or not an indoor bike session. Do not say the app can "
            "propose, queue, confirm, upload, or change a workout from this conversation."
        )
    current = adjustable_set.current
    sets = len(adjustable_set.editable_step_indices)
    matching = (
        f" Today's session repeats that set {sets} times around a fixed recovery, and a "
        "change moves every matching set together, so give the numbers for ONE set."
        if sets > 1
        else ""
    )
    fixed = ", ".join(step.label for step in adjustable_set.fixed_steps) or "none"
    return (
        "Capability right now: today's plan holds a live indoor bike session whose main "
        f"interval set is {format_interval_block(current)}.{matching} You can offer to "
        "change that set, and only that set: how many intervals, how long each effort is, "
        "what percentage of FTP it is ridden at, how long the recovery is, and what "
        "percentage of FTP the recovery is. Everything else is held exactly as prescribed "
        f"({fixed}), including cadence, and you cannot move the session to another day, "
        "change what kind of session it is, or alter anything outside that one set.\n\n"
        "If Mark asks for a change you can express in those five numbers and your answer "
        "offers it to him, end the answer with the marker on its own line, carrying the "
        "numbers the session would have AFTER the change:\n"
        f'{PROPOSAL_MARKER_OPEN}{{"repeat": {current.repeat}, '
        f'"workSec": {current.work.duration_sec}, "workPct": {current.work.power_pct}, '
        f'"restSec": {current.rest.duration_sec}, "restPct": {current.rest.power_pct}}}'
        f"{PROPOSAL_MARKER_CLOSE}\n"
        f"Whole numbers only, within these bounds: repeats {MIN_REPEATS}-{MAX_REPEATS}, "
        f"effort {MIN_WORK_DURATION_SEC}-{MAX_WORK_DURATION_SEC} seconds, recovery "
        f"{MIN_REST_DURATION_SEC}-{MAX_REST_DURATION_SEC} seconds, both percentages "
        f"{MIN_POWER_PCT}-{MAX_POWER_PCT}. The app removes the marker before Mark sees it "
        "and shows him the change with its before and after; it reaches his plan and his "
        "turbo only when he confirms it there.\n\n"
        "So describe what you are putting in front of him to confirm, and never say you "
        "have queued, applied, changed, scheduled or uploaded anything - you have not, and "
        "he has not confirmed yet. If what he wants cannot be expressed in those five "
        "numbers, say plainly that it is not a change you can make here, and what he would "
        "have to do instead; do not offer it anyway."
    )


log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ThreadPage:
    """One window of the coach conversation, plus whether an older one exists."""

    messages: list[BriefMessage]
    has_more: bool


class BriefChatService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _assert_owned_analysis(self, player: Profile, analysis_id: uuid.UUID) -> None:
        """The ownership half of ``_owned_analysis``, without loading the row.

        Same 404-for-both rule (DS190-08) and the same operator log; it simply
        selects the one column the question is about.
        """
        owner = await self.session.scalar(
            select(Analysis.user_id).where(Analysis.id == analysis_id)
        )
        if owner is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Read not found")
        if owner != player.id:
            log.info(
                "brief chat anchor belongs to another user",
                analysis_id=str(analysis_id),
                requesting_user_id=str(player.id),
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Read not found")

    async def _owned_analysis(self, player: Profile, analysis_id: uuid.UUID) -> Analysis:
        """404 for both an absent and a foreign anchor (DS190-08).

        An authenticated second user who obtains or guesses a UUID must not be
        able to distinguish "does not exist" from "exists but is not yours" —
        UUIDv4 entropy makes exploiting that split unlikely, but the split
        itself was avoidable disclosure. The distinction is kept only in the
        structured log, for operator diagnosis.
        """
        analysis = await self.session.scalar(select(Analysis).where(Analysis.id == analysis_id))
        if analysis is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Read not found")
        if analysis.user_id != player.id:
            log.info(
                "brief chat anchor belongs to another user",
                analysis_id=str(analysis_id),
                requesting_user_id=str(player.id),
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Read not found")
        return analysis

    async def history(self, player: Profile, analysis_id: uuid.UUID) -> list[BriefMessage]:
        """The turns asked from one read.

        Kept exactly as it was so the inline chat on a read still shows that
        read's own exchange rather than the whole conversation. ``user_id`` is
        filtered redundantly alongside ``analysis_id`` (DS190-09): normal
        writes always set both from the same ownership check, so no current
        HTTP path can produce a mismatched row, but a future writer or repair
        script should not be able to make one visible here.
        """
        # Batch 253 (DS237-17): ``history`` discards the row entirely, so it asks
        # only the ownership question. ``select(Analysis)`` materialised
        # ``context_packet`` and ``raw_response`` — ~6.2 KB of JSON text per row —
        # to answer a boolean.
        await self._assert_owned_analysis(player, analysis_id)
        rows = (
            (
                await self.session.execute(
                    select(BriefMessage)
                    .where(
                        BriefMessage.analysis_id == analysis_id,
                        BriefMessage.user_id == player.id,
                    )
                    .order_by(*_message_ordering())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def thread(
        self,
        player: Profile,
        *,
        limit: int = THREAD_PAGE_LIMIT,
        before: uuid.UUID | None = None,
    ) -> ThreadPage:
        """One window of the rolling conversation, oldest first.

        Batch 254 (UX241-05): the window used to be all there was. The coach held
        **276** messages and showed 60, so **216** were unreachable — up from 22 at
        Batch 192 and growing at roughly four a day, which means the window keeps
        receding. Everything Mark asked before roughly mid-August was gone from his
        view: he could not go back and find what the coach told him about a session
        or re-read an explanation, while the app *still used* that history. There
        was a gap between what the coach remembered and what Mark could see it
        remembering.

        ``before`` is the id of the oldest message already on screen; the page
        returned is the window immediately older than it. ``has_more`` says whether
        another page exists, so the client shows the control only when it leads
        somewhere.
        """
        anchor = await self._message_anchor(player.id, before) if before else None
        rows = await self._recent_messages(player.id, limit=limit, before=anchor)
        oldest = rows[0] if rows else None
        has_more = await self._exists_before(player.id, self._sort_key(oldest)) if oldest else False
        return ThreadPage(messages=rows, has_more=has_more)

    @staticmethod
    def _sort_key(row: BriefMessage) -> tuple[datetime, int, str]:
        return (row.created_utc, 0 if row.role == ROLE_USER else 1, str(row.id))

    async def _message_anchor(
        self, user_id: uuid.UUID, message_id: uuid.UUID
    ) -> tuple[datetime, int, str] | None:
        """The sort position of a message the caller already has.

        Scoped to the caller's own rows, so a foreign or invented id simply pages
        from the newest end rather than disclosing that the id exists.
        """
        row = await self.session.scalar(
            select(BriefMessage).where(
                BriefMessage.id == message_id, BriefMessage.user_id == user_id
            )
        )
        return self._sort_key(row) if row is not None else None

    async def _exists_before(self, user_id: uuid.UUID, key: tuple[datetime, int, str]) -> bool:
        found = await self.session.scalar(
            select(BriefMessage.id)
            .where(BriefMessage.user_id == user_id, *self._older_than(key))
            .limit(1)
        )
        return found is not None

    @staticmethod
    def _older_than(key: tuple[datetime, int, str]) -> tuple[Any, ...]:
        """Rows strictly before ``key`` in the thread's own three-part order.

        The order is (created_utc, role, id) because a question and its answer
        share a timestamp; paging on the timestamp alone would drop or repeat one
        of the pair at every boundary.
        """
        created, role_rank, row_id = key
        rank = case(
            (BriefMessage.role == ROLE_USER, 0),
            (BriefMessage.role == ROLE_ASSISTANT, 1),
            else_=2,
        )
        return (
            or_(
                BriefMessage.created_utc < created,
                and_(
                    BriefMessage.created_utc == created,
                    or_(
                        rank < role_rank,
                        and_(rank == role_rank, cast(BriefMessage.id, String) < row_id),
                    ),
                ),
            ),
        )

    async def _recent_messages(
        self,
        user_id: uuid.UUID,
        *,
        limit: int,
        before: tuple[datetime, int, str] | None = None,
    ) -> list[BriefMessage]:
        query = (
            select(BriefMessage)
            .where(BriefMessage.user_id == user_id)
            .order_by(
                BriefMessage.created_utc.desc(),
                case(
                    (BriefMessage.role == ROLE_ASSISTANT, 0),
                    (BriefMessage.role == ROLE_USER, 1),
                    else_=2,
                ),
                BriefMessage.id.desc(),
            )
            .limit(limit)
        )
        if before is not None:
            query = query.where(*self._older_than(before))
        newest_first = (await self.session.execute(query)).scalars().all()
        return sorted(
            newest_first,
            key=lambda row: (row.created_utc, 0 if row.role == ROLE_USER else 1, str(row.id)),
        )

    async def ask(
        self,
        player: Profile,
        analysis_id: uuid.UUID | None = None,
        *,
        question: str,
        origin_kind: str | None = None,
        origin_date: date | None = None,
        client: BriefChatClient | None = None,
        commit: bool = True,
        now: datetime | None = None,
    ) -> BriefChatTurn:
        cleaned = question.strip()
        if not cleaned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Question cannot be empty."
            )
        if len(cleaned) > QUESTION_MAX_LENGTH:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Question must be {QUESTION_MAX_LENGTH} characters or fewer.",
            )

        analysis = (
            await self._owned_analysis(player, analysis_id) if analysis_id is not None else None
        )

        # ``now`` is injectable because the propose gate and the daily cap are
        # both anchored to Mark's local day (179.3/179.4); a test that cannot
        # name "today" cannot exercise either.
        now = now or _utcnow()

        # Batch 397: one question, one answer. No ``await`` may come between looking for the
        # same question under way and marking this one, or two could both believe they are
        # the first.
        key = (player.id, cleaned)
        under_way = _answering.get(key)
        if under_way is not None:
            # The wait is as long as an answer, so the connection goes back first: a queue of
            # waiters each holding one is how the app was once shut out (Decision #310).
            if commit:
                await self.session.commit()
            await under_way.wait()
            repeat = await self._answered_already(player, cleaned, now, waited=True)
            if repeat is None:
                # It failed, so this fails with it. Paying again is for him to choose.
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_COULD_NOT_ANSWER
                )
            return repeat
        _answering[key] = finished = asyncio.Event()
        try:
            repeat = await self._answered_already(player, cleaned, now)
            if repeat is not None:
                return repeat
            return await self._answer(
                player,
                analysis,
                cleaned,
                origin_kind=origin_kind,
                origin_date=origin_date,
                client=client,
                commit=commit,
                now=now,
            )
        finally:
            del _answering[key]
            finished.set()

    async def _answered_already(
        self, player: Profile, question: str, now: datetime, *, waited: bool = False
    ) -> BriefChatTurn | None:
        """The stored turn this question already became, when it is one sent again.

        The newest turn, in the same words, within the window. Where it was asked from does
        not decide it: a question re-sent after the app was reopened comes from whatever page
        that landed on.
        """
        newest = await self._recent_messages(player.id, limit=2)
        if [row.role for row in newest] != [ROLE_USER, ROLE_ASSISTANT]:
            return None
        asked, answered = newest
        # A turn's two rows share one time; a message the coach sent by itself shares none.
        if asked.created_utc != answered.created_utc or asked.content != question:
            return None
        since = now - asked.created_utc
        if since > REPEAT_WINDOW:
            return None
        log.info(
            "coach_question_repeated",
            profile_id=str(player.id),
            seconds_since_asked=round(since.total_seconds()),
            waited=waited,
        )
        return BriefChatTurn(user_message=asked, assistant_message=answered)

    async def _answer(
        self,
        player: Profile,
        analysis: Analysis | None,
        cleaned: str,
        *,
        origin_kind: str | None,
        origin_date: date | None,
        client: BriefChatClient | None,
        commit: bool,
        now: datetime,
    ) -> BriefChatTurn:
        """Pay for one answer and store the turn."""
        analysis_id = analysis.id if analysis is not None else None
        local_today = local_date(now, player.timezone)
        await self._enforce_daily_cap(player, local_today)

        resolved_origin_kind = (
            _ANALYSIS_ORIGINS.get(analysis.analysis_type, "general")
            if analysis is not None and origin_kind is None
            else normalize_origin_kind(origin_kind)
        )
        origin = CoachOrigin(kind=resolved_origin_kind, subject_date=origin_date)

        prior_rows = await self._recent_messages(player.id, limit=MAX_HISTORY_TURNS_IN_PROMPT * 2)
        prior_messages = [_prompt_history_turn(row, player.timezone, now) for row in prior_rows]

        # Batch 178.2: assembled now, not frozen at read time, so a ride
        # completed or a plan edited after the read is visible to this answer.
        context = await ChatContextService(self.session).build(
            player, analysis, asked_at_utc=now, origin=origin, question=cleaned
        )
        system_prompt = _build_cached_system_prompt(
            analysis=analysis,
            origin=origin,
            local_today=local_today,
            app_state=context.app_state,
            adjustable_set=context.adjustable_interval_set,
            plan_capability=plan_capability_instruction(context.proposed_plan, today=local_today),
        )
        chat_client = client or AnthropicBriefChatClient()
        started = time.perf_counter()
        toolbox = CoachChatToolbox(self.session, player, cleaned, this_morning=context.this_morning)
        async with workload_slot(workload="anthropic", user_id=player.id):
            answer = await chat_client.generate(
                system_prompt=system_prompt,
                user_prompt=cleaned,
                prior_messages=prior_messages,
                # Batch 257: the lookups, bound to *this* profile. The toolbox
                # holds the authenticated player, so no tool can be executed
                # against a ``user_id`` this request did not authenticate — the
                # scoping cannot be forgotten at a call site because no call site
                # supplies it.
                toolbox=toolbox,
            )
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        checked = _answer_check(toolbox.checked)
        usage = getattr(chat_client, "last_usage", None)
        if isinstance(usage, dict):
            usage = {
                **usage,
                "durationMs": elapsed_ms,
                **({"answerCheck": checked} if checked is not None else {}),
            }
            log.info(
                "coach_answer_usage",
                profile_id=str(player.id),
                model=usage.get("model"),
                effort=usage.get("effort"),
                duration_ms=elapsed_ms,
                estimated_cost_usd=usage.get("estimatedCostUsd"),
            )
        answer_for_mark, payload, model_offered_proposal = _extract_proposal(
            _strip_history_labels(answer)
        )
        # Batch 324: a change to his proposed plan, checked against the draft as it stands.
        answer_for_mark, plan_payload, model_offered_plan_change = extract_plan_change(
            answer_for_mark
        )
        # Batch 427: a date or a claim the record says is wrong, put right in the words he reads.
        answer_for_mark, put_right = put_answer_right(answer_for_mark, context.this_morning)
        if put_right:
            log.info(
                "coach_answer_put_right",
                profile_id=str(player.id),
                checks=sorted({str(change["check"]) for change in put_right}),
            )
            if isinstance(usage, dict):
                usage["factCheck"] = put_right
        if (
            checked is not None
            and checked["fault"] == FAULT_NO_REASON
            and not readings_denied(answer_for_mark, context.this_morning)
        ):
            # ``usage`` holds this same record, so what is stored says so too.
            checked["putRight"] = True
        answer_for_mark = _guard_mark_answer(answer_for_mark, player.id)
        answer_for_mark, server_pass_on = await _pass_on_acknowledged_error(
            answer_for_mark, toolbox
        )
        answer_for_mark = _guard_mark_answer(answer_for_mark, player.id)
        if server_pass_on:
            log.info("coach_correction_passed_to_craig", profile_id=str(player.id))
        if await _keep_promised_pass_on(answer_for_mark, toolbox):
            log.info("coach_promised_pass_on_kept", profile_id=str(player.id))
        if checked is not None and not checked["putRight"]:
            # He reads the answer as it was written, and Craig hears that it was wrong.
            admin_alert(
                log,
                "coach_answer_check_missed",
                kind=KIND_BRIEF_CHECK,
                artifact="coach_answer",
                profile_id=str(player.id),
                message_id=str(toolbox.answer_id),
                fault=checked["fault"],
            )
        _log_answer_shape(answer_for_mark, player.id)
        plan_change = (
            plan_change_offer(plan_payload, context.proposed_plan, today=local_today, now=now)
            if model_offered_plan_change
            else None
        )
        if plan_change is not None and plan_change["status"] == OFFER_UNAVAILABLE:
            log.info(
                "coach offered a plan change the app cannot carry",
                profile_id=str(player.id),
                reason=plan_change["reason"],
            )

        # Batch 264 retires the keyword gate on Mark's own words. It was a proxy
        # for "he asked for a change" and it was wrong in both directions: it
        # fired on a clause about the week before, and it would have blocked a
        # plain "can we do 35/25 instead?" because "instead" is not one of its
        # ten words. What
        # replaces it is a stronger deterministic gate than any wording test —
        # the offer must resolve to a validated block that differs from what
        # today's live plan row actually prescribes.
        proposed_change = (
            _proposed_change(
                payload=payload,
                adjustable_set=context.adjustable_interval_set,
                workout_id=context.adjustable_workout_id,
                workout_version=context.adjustable_workout_version,
            )
            if model_offered_proposal
            else None
        )
        proposed_id = (
            context.adjustable_workout_id
            if proposed_change is not None and proposed_change["status"] == STATUS_PROPOSED
            else None
        )
        if proposed_change is not None and proposed_change["status"] == STATUS_UNAVAILABLE:
            log.info(
                "coach offered a change the app cannot carry",
                profile_id=str(player.id),
                reason=proposed_change["reason"],
            )

        user_message = BriefMessage(
            id=toolbox.message_id,
            user_id=player.id,
            analysis_id=analysis_id,
            origin_kind=resolved_origin_kind,
            origin_date=origin_date,
            role=ROLE_USER,
            content=cleaned,
            created_utc=now,
        )
        assistant_message = BriefMessage(
            id=toolbox.answer_id,
            user_id=player.id,
            analysis_id=analysis_id,
            origin_kind=resolved_origin_kind,
            origin_date=origin_date,
            role=ROLE_ASSISTANT,
            content=answer_for_mark,
            proposed_planned_workout_id=proposed_id,
            proposed_interval_change=proposed_change,
            proposed_plan_change=plan_change,
            generation_usage=usage,
            created_utc=now,
        )
        self.session.add(user_message)
        self.session.add(assistant_message)
        if commit:
            await self.session.commit()
            await self.session.refresh(user_message)
            await self.session.refresh(assistant_message)
        else:
            await self.session.flush()
        return BriefChatTurn(user_message=user_message, assistant_message=assistant_message)

    async def apply_plan_change(self, player: Profile, message_id: uuid.UUID) -> BriefMessage:
        """Apply the change a coach answer offered to his proposed plan (Batch 324).

        His tap is the approval. The offer applies only to the draft, at the revision, it
        was made against; otherwise it is marked stale and refused in words, so nothing is
        applied to a plan he was no longer looking at. Nothing reaches Zwift here: the plan
        goes there only when he accepts it.
        """
        from src.services.block_generator import BlockGeneratorService
        from src.services.plan_changes import BY_COACH

        message = await self.session.scalar(
            select(BriefMessage).where(
                BriefMessage.id == message_id,
                BriefMessage.user_id == player.id,
                BriefMessage.role == ROLE_ASSISTANT,
            )
        )
        offer = message.proposed_plan_change if message is not None else None
        if message is None or not isinstance(offer, dict):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=NOTHING_TO_APPLY_WORDS
            )
        if offer.get("status") == OFFER_APPLIED:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=APPLIED_ALREADY_WORDS)
        if offer.get("status") != OFFER_PROPOSED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(offer.get("words") or STALE_WORDS)
            )
        draft = await load_waiting_draft(self.session, player.id)
        if not offer_is_current(offer, draft):
            words = PLAN_GONE_WORDS if draft is None else STALE_WORDS
            message.proposed_plan_change = {**offer, "status": OFFER_STALE, "words": words}
            await self.session.commit()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=words)
        try:
            changed = await BlockGeneratorService(self.session).change(
                player,
                offer["change"],
                by=BY_COACH,
                expected_revision=int(offer["revision"]),
                commit=False,
            )
        except HTTPException as exc:
            # The change met a rule today that it met no rule when offered (a start date
            # that has since passed): his card says so, once, in the words he was refused in.
            await self.session.rollback()
            message = await self.session.get(BriefMessage, message_id)
            if message is not None:
                message.proposed_plan_change = {
                    **offer,
                    "status": OFFER_STALE,
                    "words": str(exc.detail),
                }
                await self.session.commit()
            raise
        message.proposed_plan_change = {
            **offer,
            "status": OFFER_APPLIED,
            "appliedAtUtc": _utcnow().isoformat(),
            "appliedRevision": changed["revision"],
        }
        await self.session.commit()
        await self.session.refresh(message)
        return message

    async def _enforce_daily_cap(self, player: Profile, local_today: date) -> None:
        since = day_start_utc(local_today, player.timezone)
        asked_today = await self.session.scalar(
            select(func.count())
            .select_from(BriefMessage)
            .where(
                BriefMessage.user_id == player.id,
                BriefMessage.role == ROLE_USER,
                BriefMessage.created_utc >= since,
            )
        )
        if (asked_today or 0) >= MAX_USER_TURNS_PER_DAY:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"You've asked {MAX_USER_TURNS_PER_DAY} questions today. "
                    "Pick it up tomorrow, or note it at your next check-in."
                ),
            )


def _build_system_prompt(
    *,
    analysis: Analysis | None,
    origin: CoachOrigin,
    local_today: date,
    app_state: dict[str, Any],
    adjustable_set: IntervalEditorSnapshot | None,
) -> str:
    return "\n\n".join(
        (
            _build_system_prompt_prefix(
                analysis=analysis,
                origin=origin,
                local_today=local_today,
                adjustable_set=adjustable_set,
            ),
            _app_state_system_text(app_state),
        )
    )


def _build_cached_system_prompt(
    *,
    analysis: Analysis | None,
    origin: CoachOrigin,
    local_today: date,
    app_state: dict[str, Any],
    adjustable_set: IntervalEditorSnapshot | None,
    plan_capability: str | None = None,
) -> list[AnthropicSystemTextBlock]:
    blocks: list[AnthropicSystemTextBlock] = [
        {
            "type": "text",
            "text": _build_system_prompt_prefix(
                analysis=analysis,
                origin=origin,
                local_today=local_today,
                adjustable_set=adjustable_set,
                plan_capability=plan_capability,
            ),
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": _app_state_system_text(app_state),
            # Batch 257.4 made the live block a cache breakpoint because a tool
            # round trip reads it at 0.1x rather than paying for it again. Batch
            # 258 moves the one per-question field out of this block, so the
            # same cache entry also survives a follow-up question.
            #
            # The 2026-09-06 measurement showed 22,791-24,246 tokens here (93%
            # of an unanchored question). It was already a win within a lookup
            # answer: round 2 read 25,942 tokens from cache. It was not yet a
            # win across questions because ``assembledAtUtc`` sorted first in
            # the JSON and made every rebuilt block differ at character 35.
            #
            # Cache writes still cost 1.25x, but once a follow-up is a cache read
            # the write amortises independently of whether either answer uses a
            # tool. The old +0.25x/-0.65x tool-rate break-even therefore no
            # longer describes this block. The five-minute TTL remains deliberate:
            # 74 of 141 questions were inside it; a one-hour entry costs 2x to
            # write and needs three requests before it wins.
            #
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": _assembled_at_system_text(app_state),
        },
        {"type": "text", "text": FINAL_REPLY_RULE},
    ]
    return blocks


def _build_system_prompt_prefix(
    *,
    analysis: Analysis | None,
    origin: CoachOrigin,
    local_today: date,
    adjustable_set: IntervalEditorSnapshot | None,
    plan_capability: str | None = None,
) -> str:
    parts = [SYSTEM_PROMPT]
    if analysis is not None:
        parts.append(_read_description(analysis))
    else:
        parts.append(_origin_description(origin, local_today=local_today))
    parts.append(_capability_instruction(adjustable_set))
    # Batch 324: only while a proposed plan waits for him.
    if plan_capability is not None:
        parts.append(plan_capability)
    if analysis is not None and brief_is_written(analysis):
        parts.append(f"What you wrote in that read:\n{analysis.output_markdown}")
        parts.append(
            "Mark's information behind that read, as it stood when you wrote it:\n"
            f"{_packet_json(analysis.context_packet)}"
        )
    elif analysis is not None:
        parts.append(BRIEF_NOT_WRITTEN_NOTE)
        parts.append(
            "Mark's information behind that morning, as it stood when it was graded:\n"
            f"{_packet_json(analysis.context_packet)}"
        )
    return "\n\n".join(parts)


def _app_state_system_text(app_state: dict[str, Any]) -> str:
    cacheable_state = {key: value for key, value in app_state.items() if key != "assembledAtUtc"}
    return f"Where things stand right now:\n{app_state_json(cacheable_state)}"


def _assembled_at_system_text(app_state: dict[str, Any]) -> str:
    """Keep volatile assembly metadata after every cache breakpoint (Batch 258.1)."""

    assembled_at = app_state.get("assembledAtUtc")
    return f"This context was assembled at UTC: {assembled_at}."


def _packet_json(context_packet: dict[str, Any]) -> str:
    return json.dumps(
        _packet_without_stored_system_prompt(without_low_mornings(context_packet)),
        ensure_ascii=True,
        sort_keys=True,
        default=str,
    )


#: Why a change the coach offered could not be put in front of Mark. Plain,
#: closed, and rendered by the web as a sentence — never an internal token
#: (:data:`NO_PLUMBING_RULE`), and never silence, because a claim with nothing
#: under it is the 2026-09-08 failure itself.
UNAVAILABLE_NOT_EDITABLE = "not_editable"
UNAVAILABLE_MALFORMED = "malformed"
UNAVAILABLE_OUT_OF_RANGE = "out_of_range"
UNAVAILABLE_UNCHANGED = "unchanged"


def _extract_proposal(answer: str) -> tuple[str, str | None, bool]:
    """Split Mark's copy from the change the answer carries.

    Returns the answer with the marker removed, the raw payload when there was
    one, and whether a marker was present at all. A v14-shaped bare marker is
    still removed — Mark must never see the plumbing — but carries no change, so
    it is reported as an offer with nothing under it rather than as no offer.
    """
    match = _PROPOSAL_MARKER_PATTERN.search(answer)
    if match is None:
        return answer, None, False
    cleaned = _PROPOSAL_MARKER_PATTERN.sub("", answer).strip()
    return cleaned, match.group("payload"), True


def _proposed_change(
    *,
    payload: str | None,
    adjustable_set: IntervalEditorSnapshot | None,
    workout_id: uuid.UUID | None,
    workout_version: int | None,
) -> dict[str, Any]:
    """The change to put in front of Mark, or an honest reason there is none.

    Every check here is deterministic and run against live plan rows: the model
    supplies five numbers and nothing else decides. ``validate_interval_block``
    bounds each leg exactly as it does for a number typed into the editor, so a
    coach-composed change is not a wider authority than Mark's own.
    """
    if adjustable_set is None or workout_id is None:
        return {"status": STATUS_UNAVAILABLE, "reason": UNAVAILABLE_NOT_EDITABLE}
    if payload is None:
        return {"status": STATUS_UNAVAILABLE, "reason": UNAVAILABLE_MALFORMED}
    try:
        parsed = json.loads(payload)
    except ValueError:
        return {"status": STATUS_UNAVAILABLE, "reason": UNAVAILABLE_MALFORMED}
    # A payload of the wrong shape and a payload of the wrong size are different
    # answers to Mark: one is the app failing to read an offer, the other is the
    # offer being outside what this editor may set.
    if not isinstance(parsed, dict) or any(field not in parsed for field in PROPOSED_BLOCK_FIELDS):
        return {"status": STATUS_UNAVAILABLE, "reason": UNAVAILABLE_MALFORMED}
    current = adjustable_set.current
    try:
        block = block_from_proposal(parsed, current=current)
    except HTTPException:
        return {"status": STATUS_UNAVAILABLE, "reason": UNAVAILABLE_OUT_OF_RANGE}
    if block == current:
        return {"status": STATUS_UNAVAILABLE, "reason": UNAVAILABLE_UNCHANGED}
    return {
        "status": STATUS_PROPOSED,
        "plannedWorkoutId": str(workout_id),
        "plannedWorkoutVersion": workout_version,
        "matchingSets": len(adjustable_set.editable_step_indices),
        "current": block_to_source(current),
        "changeTo": block_to_source(block),
        "currentLabel": format_interval_block(current),
        "changeToLabel": format_interval_block(block),
        "heldConstant": [step.label for step in adjustable_set.fixed_steps],
    }


def _packet_without_stored_system_prompt(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if key == "system" and isinstance(item, str):
                cleaned["systemHash"] = prompt_system_hash(item)
                continue
            cleaned[key] = _packet_without_stored_system_prompt(item)
        return cleaned
    if isinstance(value, list):
        return [_packet_without_stored_system_prompt(item) for item in value]
    return value

# Batch 407 — the reviewer's wording faults: the words (signed off 23 Dec)

**Signed off by Craig, 23 Dec** ("All as recommended"): every word and prompt change below, the regeneration decision in section 10, and the paid runs it names once the credit is checked. Every new line Mark will read, and every change to what the
morning brief, the weekly review, the coach and the strength read are told. Every figure
and date here is invented.

## 1. The bedroom and the wind, in the brief (407.2, 407.5)

**Where:** the first lines of the brief's "Thermal / environment" section. The model then
says what they mean in a sentence or two, with no figure.

**Why:** the model put the packet's right figures together wrongly: a low and a wake-up
reading below the disruption band said to be "at or above" it; the reading when he fell
asleep called the start of the cool-down (the room cools first, then he falls asleep);
a gust called the wind.

**The room overnight**, when the readings are his night's (the app has his sleep times):

> - **Bedroom overnight:** peak {peak}°C ({where the peak sits}), low {low}°C ({where it sits}), {last}°C when you woke ({where it sits}).

The first "where it sits" names the band; the next two say "it":

> {above / inside / below} the {band low}–{band high}°C band where a warm room starts to disturb sleep

> {above / inside / below} it

"Inside" includes both edges, so a peak of exactly 20.0°C is inside the band.

**Before bed**, from where the evening's readings began (21:30) to their low, then the
reading when he fell asleep:

> - **Before bed:** the room cooled from {start}°C to {low}°C, {target words}, and was {onset}°C when you fell asleep.

When the evening's first reading was already its lowest:

> - **Before bed:** the room didn't cool: its lowest was {low}°C, {target words}, and it was {onset}°C when you fell asleep.

The target words, against his pre-cool target from his sleep protocol:

> short of your {target}°C pre-cool target

> reaching your {target}°C pre-cool target

**The wind**, only on a night the wind is flagged (gusts of 30 mph or more), the only nights
the brief has spoken of it; whole numbers, as the Bedroom card shows the wind:

> - **Overnight wind:** up to {wind} mph, with gusts to {gust} mph.

(If the forecast ever gives a gust without a sustained wind: "- **Overnight wind:** gusts to {gust} mph.")

**Example:**

> - **Bedroom overnight:** peak 20.6°C (above the 19.5–20.0°C band where a warm room starts to disturb sleep), low 19.2°C (below it), 19.3°C when you woke (below it).
> - **Before bed:** the room cooled from 20.6°C to 20.2°C, short of your 17°C pre-cool target, and was 20.5°C when you fell asleep.
> - **Overnight wind:** up to 14 mph, with gusts to 36 mph.

**What the model is now told** (replacing the sentence that had it put the figures
together; changed again on 23 Dec so a room that never cooled is not praised, 407.2):

> The app opens the Thermal / environment section with its own lines, from environment.thermalReview: the bedroom's readings overnight against the disruption band, its cool-down before bed and, on a night the wind is flagged, the wind and its gusts. Never restate those readings, the cool-down, the target or the wind in figures, anywhere in the brief, and never write those lines yourself: in a sentence or two, say what the night's flags mean for his sleep. The room cools before bed first and he falls asleep after, so the cool-down never starts at the reading when he fell asleep. When flags contains `precool_credited`, the room cooled by a degree or more before bed: tell him the cooling before bed worked, in plain words ("the room cooled well before bed"), even though it stopped above targetPreCoolC. When it contains `room_cool_before_bed`, the room was already below the band before bed without much cooling: say the room was already cool before bed, never that the cooling worked or that it cooled well. Never say "credited", "credit" or "a miss" about either.

The section's own instruction in the brief's contract becomes:

> The app writes the room's figures as this section's first lines: say in a sentence or two what the night's flags mean for his sleep, with no figure.

## 2. Before bed: the cool-down that never happened (407.2, added 23 Dec)

**No new words for Mark.** The app's flag for "the room was cooled before bed" was also set
whenever the room was already below the band before bed, so in winter it was set every
night (all 12 credited mornings from 11 to 23 Dec cooled by less than a degree; two not at
all), and the brief was told to say the cooling worked. Now the flag is kept for a real
cool-down (a degree or more), a room already cool gets its own flag, and the model is told
which to say (the instruction in section 1).

## 3. The breathing-rate notice (407.9)

**Where:** Home's breathing-rate notice, on a morning that already holds his report of
being unwell (a symptom in his check-in or note, or a fever or chest follow-up still open).
The notice keeps its figures; only its last sentences change.

**Why:** on 11 Dec it asked him to report a cold the day after he had reported a fever.

**Today, on every such morning:**

> That can be the start of a cold. If you feel one coming, tell me in your check-in.

**New, only when he has already reported being unwell:**

> You've already told me you've been unwell, so there's nothing to add unless something changes.

Every other morning keeps today's words.

## 4. The Tonight sentence in Today's call (407.3, 407.4)

**No new words for Mark.** When the packet carries tonight's advice, the app writes the
call's last sentence itself from that advice and its evidence, word for word (the words
signed off in Batch 320, which Home already shows). The model no longer writes one then,
and the 120-word limit counts only the model's own part, as it already does for the
holiday and dumbbell lines.

**The call's instruction in the brief's contract becomes:**

> Write this section first, before every other section. Its first line is todaysCall.headline and todaysCall.readingWords exactly as they are stored, separated by " · " (when the headline is "Easy riding only", the headline alone: no reading). Then, in about 80 words for the whole section and never more than 120, not counting the lines the app adds: two or three of his own numbers against his usual, the ones verdict.graded names; one sentence that begins "Because", says why in his words, and ends with what that means for today's session (for example "…, the ride stands as planned"), never "domain" or "autonomic"; and one sentence that begins "This would change it:" and says what would move the call. When the packet carries tonightAdvice, write no "Tonight:" sentence: the app adds tonightAdvice's own line and evidence at the end of this section. When it carries none, end with one sentence that begins "Tonight:" with one thing for tonight that the packet supports, and no cause the packet does not draw, or with nothing (never a sentence saying there is none). Quote only figures the packet holds. Never write Green, Amber, Red or verdict. If he asked a question, its answer goes straight after this section under its own "## Your question" heading, never inside this section; everything else goes in the sections below.

## 5. The morning brief: what else the model is now told (407.6, 407.7, 407.11)

**His check-in word** (added to the check-in rule):

> Quote the word as he chose it, never with a word before it that changes it and never blended with the graded summary's words (never "well below Meh" or "about Meh"); anything his note adds goes in a sentence of its own. Name a day by its date in words or by the weekday the packet gives it (recordedDisruptions' startDay and endDay); never work out a weekday yourself.

**His usual HRV** (in the usual-HRV rule):

> Give it as a whole number, a half rounding up (52.5 is 53), wherever you set an HRV figure against his usual, and never give last night's reading or any other figure as his usual: […] Where verdict.graded.summary sets his week against his usual for a recovery week, keep its words, "your usual for a recovery week", and never call that figure simply your usual.

**The easy day back** (in the symptom rule):

> easing.day counts this morning: day 1 of 2 is today, his first easy day back, never an earlier day.

**The morning's move** (in the swap rule):

> […] rather than soften, and name that move in Today's call, by the day it moves to, as one tap on Home.

**In the packet, no words for Mark:** recordedDisruptions gains startDay and endDay, each
date with its weekday ("Sunday 13 Dec"), so the model never works a weekday out.

## 6. The brief's checks and the one repair call (407.6, 407.7, 407.11)

The app checks each brief before Mark sees it; a miss it can fix goes to the one repair
call, which may change wording but never a figure. Three new checks, each with what the
repair call is asked (instructions to the model, never shown to Mark):

- **His check-in word** with a word before it:

> Give his check-in word exactly as he chose it, "you said you felt {label}", never with a word before it that changes it (the brief says "{phrase}"); anything his note adds goes in a sentence of its own.

- **A range claim** the metrics list contradicts ("your numbers are all within your usual
  range", "nothing … is out of the ordinary", a named reading "inside" its range):

> In the sentence "{sentence}", his {measure} is {position} his usual range, not inside it: say that in the same sentence, and change no figure.

- **A suggested move the call never names:**

> In the "Today's call" section, say in a few words that Home offers, in one tap, to move the hard session from {hard day} to {day} and bring the easier one forward. Add no figure.

**Measured on the 48 stored v71 briefs (11 Nov–23 Dec):** the range check would have
flagged 13 (every one a real contradiction, the reviewer's five included), the check-in
check 3, the move check 1.

**His usual HRV, corrected in code:** because the repair cannot change a figure, the app
replaces a wrong "usual" in an HRV clause with his usual as the packet holds it, and
records that it did. The metrics list's line about his recovery-week usual appears only
when the call gives that usual.

## 6a. The app's own line when nothing is off (407.11, signed off 24 Dec)

Found by the 23 Dec eval: with nothing rated off, the app's own reason line said every reading
was inside his usual range, though the metrics list could put one just outside it. 12 of the
13 range faults to 23 Dec came on such mornings, and the repair may not change the app's words.

Before: "Your numbers are all within your usual range."

After: "Nothing is far enough from your usual to change today."

It shows wherever the graded summary shows today: Home's reason line, and the reasons the
brief is given.

## 7. The weekly review and a symptom that still holds (407.8)

**Why:** the 13 Dec review set out the week ahead as planned while a fever's floor and
its follow-up still held, because the review was never given them. Its packet now carries
the latest morning's symptom state (the app's own words for it, nothing of his).

**What the review is now told:**

> symptomHold, when present, is a symptom that still held on his latest morning (morning), and the week ahead waits on it. Kind floor is the symptom he reported that morning (label) and the training it allows (planLine); fever_follow_up and chest_follow_up mean Home asks him each morning until he says it has gone (for the chest, also that he has spoken to his GP or 111), and riding stays easy until then; chest_question means Home is waiting for his answer about a possible chest or heart symptom; fever_return is his easy days back after a fever, which run to easyUntil. While it holds, open the forward-looking part by saying that every session planned for the week ahead waits on it (for fever_return, the sessions up to easyUntil, by its weekday), in the app's own words where it gives them (reason, planLine), and present no session it covers as going ahead as written. Never say when it will clear, and never decide for him whether it has.

## 8. The coach chat (407.10)

**Why:** 8, 9 and 15 Dec it said a move between days needs the week edit (and an
approval), though Mark had just made one from today's card; on 15 Dec four answers denied
the morning had offered a move, because the chat's record of each morning never carried
it; and on his first easy day back it said a ride "would still fit", then that it was too
much.

**What the chat is now told:**

> Mark moves a session himself, at once and with no approval, in any of three places: Swap day on today's card, the Week page (Edit week), or the one-tap move Home offers when the morning suggests one (recentMornings' swapOffered); all three make the same move. You cannot move a session from this conversation: say where he can, and never tell him a move needs the week edit or anyone's approval.

> On his easy days back after a symptom, the riding todaysSymptomAnswer's planLine names is the most each of those days allows: never say a harder or longer session would still fit on one of them, and give the same answer each time he asks.

**Its record of each morning** gains the move that morning offered, and is told:

> `swapOffered` is the move that morning offered on Home, in one tap, instead of easing `session`, for that day's `reasons`: never say that morning offered no move or held no reason for one.

## 9. The strength read (407.12)

**Why:** on 15 and 21 Dec it set his loaded-dumbbell sessions beside a weekly rate that
counts every strength session, circuits included, and called it his dumbbell pace.

**In the packet:** his loaded sessions' own weekly rate over four weeks.

**What the read is now told** (added to the session-load rule):

> sessionsPerWeek4w, sessionsPerWeek12w, trend and trendReason count every strength session, his circuits included: never give one of them as his dumbbell rate or the pace to get back to; his loaded-dumbbell rate is loadedSessionsPerWeek4w.

## 10. Versions

One bump per changed prompt: morning brief v71 → v72, weekly review v16 → v17, coach chat
v33 → v34, strength read v12 → v13.

**What each bump withdraws, and what is regenerated (Craig's yes, 23 Dec):** none of
the four reads filters on its version (`prompt_artifacts`), so nothing Mark can open goes
missing.

| Prompt | On a bump | Regenerated |
|---|---|---|
| Morning brief | Self-heals: a morning is rewritten only when it is next generated | Nothing by hand; the first v72 brief is the morning after the merge |
| Weekly review | Old reviews stay served as written | Nothing; the next Sunday's review is the first v17 |
| Coach chat | Past answers stay what was said | Nothing |
| Strength read | Self-heals, same-day reads only | Nothing by hand |

Merge in the evening, after 22:15 London and outside a loop fix's watch, so no brief of the
day is rewritten. Paid runs: one eval pass on the morning recording ($1.07, counted free)
and the trial on the faulty mornings, the 13 Dec review, the 15 Dec strength read and the
chat turns (approved 16 Dec, capped at $3), both after the Anthropic credit is checked.

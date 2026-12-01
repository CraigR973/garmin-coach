# Batch 396 — the app's own parts of the brief (signed off by Craig, 1 Dec)

**Signed off as written on 1 Dec** ("Yes, sign off"), after a before-and-after on real mornings.
Removing REM's age band from the metrics table (Home and the brief) was asked with it and not
answered, so the table keeps it.

The daily reviewer's first findings were figures and reasons the brief got wrong although the
app held the right ones. The app now writes those parts itself, so the model cannot. Every
Mark-facing line that is new or moved is below, with invented figures.
`apps/api/tests/test_batch_396_app_sections.py` and `test_batch_396_words_and_guard.py` hold the
app's lines to this file. No prompt changes, so there is no paid test and nothing stored is
withdrawn.

## 1. The metrics list (every brief)

**Where:** the written brief's "Metrics vs baselines". It replaces the model's list, in the form
signed off in Batch 352 ("62, against your usual 58 and inside your usual range of 52-64").
"Just above" and "just below" follow the table on the same page ("just above, still typical").

> **Age-adjusted sleep score:** 71, against your usual 80 and below your usual range of 74–86.
>
> **Sleep score:** 64, against your usual 75 and below your usual range of 68–81.
>
> **7-day average HRV:** 51 ms, against your usual 55 ms and below your usual range of 54–58 ms.
>
> **Resting heart rate:** 52 bpm, against your usual 50 bpm and just above your usual range of 49–51 bpm.
>
> **Training readiness:** 62, against your usual 62 and inside your usual range of 55–70.
>
> **Average respiration:** 13 breaths a minute, against your usual 13 and inside your usual range of 12–13.
>
> **Average Pulse Ox:** 96%, against your usual 96% and inside your usual range of 95–97%.
>
> **Body Battery charge:** 58, against your usual 52 and inside your usual range of 48–60.
>
> **Body Battery drain (2 Mar, your last finished day):** 40, against your usual 52 and below your usual range of 48–60.
>
> **REM sleep:** 17.0% of measured sleep (deep + light + REM + awake), against your usual 19.0% and inside your usual range of 16.2–21.4%.
>
> **Also on 2 Mar:** Body Battery ended the day at 19 and stress averaged 27. There's no usual yet to set those against.

**In a recovery week**, when today's call judges his HRV against that week's own usual, the HRV
line ends:

> Today's call sets it against 57 ms, your usual for a recovery week.

**New words:** the "Also on" line and the recovery-week sentence. The rest is the signed-off form.

## 2. The call on a day with no session

**Where:** "Today's call" in the brief on a holiday, a rest day or a day with no plan loaded. Home
already shows every one of these words: the headline and reading, the line, the reason, and
tonight's advice with its evidence. The model's "Because…" and "This would change it…" go,
because on such a day there is nothing to change.

> Holiday · Some fatigue
>
> Enjoy the break. The plan picks up when you're home. One thing is clearly off: your 7-day HRV average has been below your usual for 4 mornings running (51 ms against 55).
>
> Tonight: no alcohol, and a quiet last hour without screens. General advice; the app hasn't measured it for you.

> Rest day · Some fatigue
>
> Good timing — there's some fatigue about, and today lets it clear. One thing is clearly off: your 7-day HRV average has been below your usual for 4 mornings running (51 ms against 55).
>
> Tonight: no alcohol, and a quiet last hour without screens. General advice; the app hasn't measured it for you.

**Tonight:** when nothing is off the app has no advice for tonight, so the model's own "Tonight:"
sentence stays (23 Nov's was about something he had noted himself).

**The model keeps the call** when there is more to say than Home's words: a symptom or a question
about one, a chest or fever follow-up, a very high blood pressure, a note the app could not read,
a score the app would not trust on its own (the age-credit guard), or a night that did not come
through.

**On every other day** the model keeps the call too; only its first line ("Green light ·
Recovered") is put back when it drops it, as on 26 and 29 Nov.

## 3. Which heart reading was off (Home's Tonight card)

**Replaces:** "Your heart readings are down", which the brief turned into "heart-rate readings"
and "heart-rate recovery signal" on mornings his resting heart rate was normal. The advice after
it is unchanged.

> Your 7-day HRV average is below your usual

> Last night's HRV was below your usual

> Your resting heart rate is above your usual

> Your HRV is below your usual and your resting heart rate is above it

## 4. The wind-down breathwork line (Today's actions)

**Replaces:** "Helps down-regulate the recovery signal before bed."

> A few minutes of slow breathing to settle before bed.

**Replaces, in the plan notes the brief is written from:** "Add a short breathwork session today
to help down-regulate the recovery signal."

> Add a short breathwork session today to help you wind down.

## 5. Not words, but he will notice

- The brief's model no longer receives the age band of a sleep stage, so it cannot compare REM,
  deep or light sleep with one (Craig, 3 Nov, 369.3). The table on the page keeps its age column.
- The model no longer receives the mean beside the median, so it cannot quote two usuals.
- Post-session reads are given the session's local start and end, and a walk's moving, stopped
  and paused minutes by name.
- The metrics table judges REM on the figures as printed, as the new list does, so the two on one
  page cannot disagree at the edge of his range.

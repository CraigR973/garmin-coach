import presentation from '../../../api/src/presentation.json';
import { Check, Minus, TriangleAlert } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * The last-night comparison table: each metric's value, then how it compares to
 * the user's own normal and to the typical person their age, stated as the
 * difference (the verdict is what you read, not a raw value). It is a bare table
 * — it renders inside the "Last night's sleep" card on Home, so it has no card
 * chrome or title of its own.
 *
 * It joins two server-computed reads (both on the daily-loop morning analysis):
 * `metricsVsBaselines` (`_metrics_vs_baselines`, the "vs your own normal" frame)
 * and `ageComparison` (`services/age_norms.py`, the population frame). The two
 * frames cover different metrics — only resting HR and HRV have both — so a
 * column with no yardstick renders "—".
 *
 * This component only renders. Each frame's tone is direction-aware (a low
 * resting HR is good, a high VO₂max is good), so the difference text is tinted
 * green/amber with the good/bad call already made.
 */

type Tone = 'good' | 'warn' | 'neutral';

/**
 * One metric's "vs your own normal" frame (`_metrics_vs_baselines` on the
 * daily-loop morning analysis). This type used to be exported from
 * `MetricsBaselineTable`; that table and the standalone `/baselines` page were
 * retired in Batch 35 once the range folded into this table, so the type now
 * lives here — its sole remaining consumer.
 */
export interface MetricBaselineRow {
  metricKey: string;
  label: string;
  currentValue?: number | null;
  baselineMedian?: number | null;
  baselineMean?: number | null;
  deltaVsBaseline?: number | null;
  lowerQuartile?: number | null;
  upperQuartile?: number | null;
  sampleCount?: number;
  excludedSampleCount?: number;
  reliabilityStartDate?: string | null;
  basis?: string;
  unavailableReason?: string;
  /** Batch 230: the population frame for a metric that also has a personal one
   *  (REM today), so a night that is normal for him and below the band reads as
   *  both rather than as neither. Server-computed from the same age row the
   *  Sleep page's stage table renders, so the two cannot disagree. */
  ageFrame?: {
    ageBand: string;
    bandLow: number;
    bandHigh: number;
    unit?: string;
    tone: Tone;
    descriptor: string;
  };
}

export interface AgeComparisonRow {
  metricKey: string;
  label: string;
  value: number;
  unit: string;
  ageAverage: number | null;
  ageBand: string;
  betterDirection: 'higher' | 'lower';
  tone: Tone;
  descriptor: string;
  bandLow?: number | null;
  bandHigh?: number | null;
  garminTargetLow?: number | null;
  garminTargetHigh?: number | null;
}

export interface AgeComparison {
  age?: number | null;
  ageBand?: string | null;
  fitnessAge?: number | null;
  fitnessAgeDelta?: number | null;
  fitnessAgeTone?: Tone | null;
  rows: AgeComparisonRow[];
  sleepRows?: AgeComparisonRow[];
  /** Batch 230: the one denominator every `sleepRows` percentage is a share of,
   *  in words. Stated where the numbers are, so a stage % that will not divide
   *  into Garmin's displayed Duration says why. */
  sleepStagePctBasis?: string;
  /** Batch 250 (HS240-14): the *band's* denominator, which is not the values'.
   *  Ohayon's percentages are shares of total sleep time while these are shares
   *  of measured sleep, so each band sits high — 0.8 points for REM, 4.7 for
   *  light — and a value just under a floor is nearer it than it looks. */
  sleepBandBasis?: string;
  /** Batch 250 (HS240-05): what the REM value being judged actually is. Reaches
   *  the model's packet and shapes the prose; deliberately not rendered as a
   *  standalone claim on screen. */
  remMeasurementBasis?: string;
}

// Direction of "better" per metric key. This list must cover every key the
// backend emits as a baseline row (services/metric_baselines.py::sample_values):
// sleep_score, age_adjusted_sleep_score, readiness_score, resting_heart_rate_bpm,
// body_battery_charge, body_battery_drain, average_spo2_pct, average_respiration,
// hrv_7_day_avg_ms. A key missing here reads as "no direction", so an out-of-band
// value in the *good* direction (e.g. readiness above your normal) would render
// as a ⚠ warning — the bug this covers. Keep in sync when a new baseline metric
// is added — `body_battery_drain` (Batch 216) is the one deliberate exception:
// it has no health-desirable direction (a heavier or lighter day than normal is
// just notable, not good or bad), so it stays out of both sets and always reads
// as a plain deviation rather than a false "good"/"bad" call.
const HIGHER_IS_BETTER = new Set([
  'sleep_score',
  'age_adjusted_sleep_score',
  'readiness_score',
  'hrv_7_day_avg_ms',
  'body_battery_charge',
  'average_spo2_pct',
  // Batch 227: REM now has a personal baseline, so a night above his own upper
  // quartile reads green here even though it may still sit below the population
  // age band — which is the whole point of giving it one.
  'rem_sleep_pct',
]);
// Resting HR and overnight respiration both read as concerns when they rise above
// the personal baseline (elevated respiration can signal stress/illness/poor recovery);
// below the baseline is fine, so out-of-band-low stays green.
const LOWER_IS_BETTER = new Set(['resting_heart_rate_bpm', 'average_respiration']);

const BASELINE_UNIT: Record<string, string> = {
  average_spo2_pct: '%',
  rem_sleep_pct: '%',
};

// Batch 389: the metrics whose every reading is a whole number. A quartile of one is
// interpolated (his sleep score's lower quartile was 69.75 on 12 Nov 2026) and a median
// can fall on a half (67.5), so his usual range and usual show whole: the range rounded
// inwards (lower edge up, upper edge down), so a whole reading is inside the printed
// range exactly when it was inside the true one, and the usual half up. Mornings graded
// from Batch 389 arrive whole from the server; this does the same for mornings stored
// before it. Over every stored morning it moves no row's call. REM share keeps its
// precision. Keep in sync with WHOLE_NUMBER_METRICS in
// apps/api/src/services/personal_baselines.py.
const WHOLE_NUMBER_METRICS = new Set([
  'sleep_score',
  'age_adjusted_sleep_score',
  'readiness_score',
  'resting_heart_rate_bpm',
  'hrv_7_day_avg_ms',
  'body_battery_charge',
  'body_battery_drain',
  'average_spo2_pct',
  'average_respiration',
]);

// Batch 396: a percentage share (REM) prints to one place, so it is judged to one place: the
// brief's own list on the same page is, and 16.18 against an edge of 16.21 reads "16.2%"
// beside "16.2–21.4%" on both. Half up, as the server rounds it.
const oneDecimal = (value: number | null | undefined) =>
  value == null ? value : Math.floor(value * 10 + 0.5) / 10;

/** A row's reading, usual and usual range as he reads them (Batch 389, Batch 396). */
function printedRow(row: MetricBaselineRow): MetricBaselineRow {
  if (!WHOLE_NUMBER_METRICS.has(row.metricKey)) {
    return {
      ...row,
      currentValue: oneDecimal(row.currentValue),
      baselineMedian: oneDecimal(row.baselineMedian),
      lowerQuartile: oneDecimal(row.lowerQuartile),
      upperQuartile: oneDecimal(row.upperQuartile),
    };
  }
  const { lowerQuartile: lq, upperQuartile: uq, baselineMedian: median } = row;
  let lower = lq == null ? lq : Math.ceil(lq);
  let upper = uq == null ? uq : Math.floor(uq);
  if (lq != null && uq != null && lower != null && upper != null && lower > upper) {
    // Too narrow to hold a whole number (only over a handful of samples): both half up.
    lower = Math.round(lq);
    upper = Math.round(uq);
  }
  return {
    ...row,
    lowerQuartile: lower,
    upperQuartile: upper,
    baselineMedian: median == null ? median : Math.round(median),
  };
}

// Which baseline metric an age-norm row lines up against. Resting HR shares a
// key; the age HRV norm is overnight RMSSD, which we sit against the 7-day HRV
// baseline. VO₂max has no nightly baseline, so it appends as an age-only row.
// REM stays absent here, but not for Batch 227's reason: this map joins
// `ageComparison.rows`, and REM's age row lives in `sleepRows`. Batch 230 gives
// it the band through the server-computed `ageFrame` on its baseline row
// instead, so the frame reaches every surface rather than only `/sleep`, where
// `SleepStageAgeTable` happens to render.
const AGE_TO_BASELINE_KEY: Record<string, string> = {
  resting_heart_rate_bpm: 'resting_heart_rate_bpm',
  hrv_overnight_ms: 'hrv_7_day_avg_ms',
};

const toneText: Record<Tone, string> = {
  good: 'text-success-text',
  warn: 'text-warning-text',
  neutral: 'text-text-muted',
};

function ToneIcon({ tone, className }: { tone: Tone; className?: string }) {
  const Icon = tone === 'good' ? Check : tone === 'warn' ? TriangleAlert : Minus;
  return <Icon className={cn('h-4 w-4 shrink-0', className)} aria-hidden />;
}

function fmt(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

// The baseline range as a compact "lower–upper" string (e.g. "46–52"), or a
// "~center" fallback when quartiles are missing. Folded in under last night's
// value now that the standalone baselines table is retired (Batch 35).
function formatBaseline(row: MetricBaselineRow): string {
  const unit = BASELINE_UNIT[row.metricKey] ?? '';
  if (row.lowerQuartile != null && row.upperQuartile != null) {
    return `${fmt(row.lowerQuartile)}–${fmt(row.upperQuartile)}${unit}`;
  }
  const center = row.baselineMedian ?? row.baselineMean;
  return center == null ? '—' : `~${fmt(center)}${unit}`;
}

interface Diff {
  tone: Tone;
  text: string;
}

// "vs your own normal" as a difference: inside the printed quartile range reads
// "in range"; just outside it but inside the tolerance reads a *named* near-miss;
// beyond that reads "<n> above/below", tinted by whether that direction is good
// for the metric.
//
// Batch 230 — why the near-miss has its own words. The tolerance is defensible:
// quartiles over 76–84 nights are noisy and a hard edge would report 0.1 outside
// as a deviation. But it was invisible, so the table printed 45–49, printed 50,
// and said "in range" — a claim Mark could disprove with one subtraction, and it
// happened twice on consecutive days (HRV 50 read "in range" on 26 Aug, HRV 51
// read "2 above" on the 27th). Two options were rejected. Printing the widened
// range (45–50.4) makes "in range" true but stops the printed range being his
// quartile range, changing the meaning of a figure on every row. Measuring the
// magnitude from the tolerance bound rather than the quartile makes the reading
// continuous from zero, but the number then reconciles against nothing the table
// shows — trading a visible contradiction for an invisible one. So: the printed
// range stays the quartile range, the magnitude keeps measuring from it (5 above
// is still 76−71, and Mark can check it), and the only thing that changes is that
// the tolerance zone stops claiming membership of a range it sits outside.
function baselineDiff(row: MetricBaselineRow): Diff | null {
  const current = row.currentValue;
  const center = row.baselineMedian ?? row.baselineMean;
  if (current === null || current === undefined || center == null) return null;

  const lower = row.lowerQuartile ?? center;
  const upper = row.upperQuartile ?? center;
  const tol = Math.max(Math.abs(center) * 0.03, 0.5);

  if (current >= lower && current <= upper) {
    return { tone: 'good', text: 'in range' };
  }
  if (current >= lower - tol && current <= upper + tol) {
    return {
      tone: 'good',
      text: `just ${current > upper ? 'above' : 'below'}, still typical`,
    };
  }
  const above = current > upper + tol;
  const magnitude = above ? current - upper : lower - current;
  const good =
    (above && HIGHER_IS_BETTER.has(row.metricKey)) ||
    (!above && LOWER_IS_BETTER.has(row.metricKey));
  return { tone: good ? 'good' : 'warn', text: `${fmt(magnitude)} ${above ? 'above' : 'below'}` };
}

// "vs the typical person your age" as a difference off the population average.
// Tone is pre-computed direction-aware by age_norms; near-average reads as a
// flat "about average" rather than a tiny signed number.
function ageDiff(row: AgeComparisonRow): Diff {
  if (row.ageAverage == null) return { tone: 'neutral', text: '—' };
  if (row.tone === 'neutral') return { tone: 'neutral', text: 'about average' };
  const delta = row.value - row.ageAverage;
  return { tone: row.tone, text: `${fmt(Math.abs(delta))} ${delta >= 0 ? 'above' : 'below'}` };
}

interface UnifiedRow {
  key: string;
  label: string;
  current: number | null | undefined;
  currentUnit: string;
  baseline: MetricBaselineRow | null;
  age: AgeComparisonRow | null;
}

// Left-join the two frames into one row per metric: every baseline metric, then
// any age-only metric (VO₂max) appended.
function buildRows(baseline: MetricBaselineRow[], ageRows: AgeComparisonRow[]): UnifiedRow[] {
  const byBaselineKey = new Map<string, AgeComparisonRow>();
  const ageOnly: AgeComparisonRow[] = [];
  for (const a of ageRows) {
    const bkey = AGE_TO_BASELINE_KEY[a.metricKey];
    if (bkey) byBaselineKey.set(bkey, a);
    else ageOnly.push(a);
  }

  const rows: UnifiedRow[] = baseline.map((b) => {
    const a = byBaselineKey.get(b.metricKey) ?? null;
    byBaselineKey.delete(b.metricKey);
    return {
      key: b.metricKey,
      label: b.label,
      current: b.currentValue,
      currentUnit: BASELINE_UNIT[b.metricKey] ?? '',
      baseline: b,
      age: a,
    };
  });

  // Age metrics with no matching baseline row (VO₂max always; RHR/HRV only if a
  // baseline hasn't been computed yet) get their own row with no "normal".
  for (const a of [...ageOnly, ...byBaselineKey.values()]) {
    rows.push({
      key: a.metricKey,
      label: a.label,
      current: a.value,
      currentUnit: a.unit,
      baseline: null,
      age: a,
    });
  }
  return rows;
}

export function MetricComparisonTable({
  rows: baselineRows,
  ageComparison,
}: {
  rows: MetricBaselineRow[];
  ageComparison: AgeComparison | null;
}) {
  const age = ageComparison ?? { rows: [] };
  // Batch 389: the range and usual he reads are whole for a whole-number metric, and the
  // call is made against the range as printed (Batch 230's rule).
  const rows = buildRows(baselineRows.map(printedRow), age.rows);

  if (rows.length === 0) {
    return (
      <p className="text-sm text-text-secondary">
        This fills in as more nights sync — your baselines and age comparison need a little history
        first.
      </p>
    );
  }

  const reliabilityNote = baselineRows.some(
    (r) => (r.excludedSampleCount ?? 0) > 0 && r.reliabilityStartDate,
  );
  const hasAge = rows.some((r) => r.age != null || r.baseline?.ageFrame != null);

  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-xl border border-border">
        <table className="w-full border-collapse text-sm">
          <thead className="bg-surface-elevated">
            <tr>
              <th className="px-2 py-2 text-left font-semibold text-text-secondary sm:px-3">
                Metric
              </th>
              <th className="px-2 py-2 text-right font-semibold text-text-secondary sm:px-3">
                Last night
              </th>
              <th className="px-2 py-2 text-right font-semibold text-text-secondary sm:px-3">
                Status
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              // Last night's number is tinted by whether it sat in the baseline
              // band (direction-aware, so an out-of-band value in the *good*
              // direction stays green), with the range shown as a muted sub-line.
              // This replaces the separate "vs your normal" column (Batch 35).
              const diff = row.baseline ? baselineDiff(row.baseline) : null;
              const range = row.baseline ? formatBaseline(row.baseline) : null;
              // The "vs your age" column (Batch 55) is mostly empty dashes — most
              // metrics have no age norm — so it folds into a per-row descriptor
              // that only renders when this metric actually has one.
              const age = row.age ? ageDiff(row.age) : null;
              const ageFrame = row.baseline?.ageFrame ?? null;
              const primaryStatus = diff ?? age;
              return (
                <tr key={row.key} className="border-t border-border">
                  <td className="px-2 py-2 text-text-primary sm:px-3">
                    <div className={row.key === 'sleep_score' && presentation.emphasis ? 'font-bold' : undefined}>
                      {row.key === 'sleep_score' && row.label === 'Sleep score' ? presentation.sleepLabel : row.label}
                    </div>
                    {row.baseline?.basis && (
                      <div className="mt-0.5 text-xs leading-snug text-text-muted">
                        {row.baseline.basis}
                      </div>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right font-semibold tabular-nums sm:px-3">
                    <div
                      className={cn(
                        'font-semibold tabular-nums',
                        diff ? toneText[diff.tone] : 'text-text-primary',
                      )}
                    >
                      {row.current == null ? '—' : `${fmt(row.current)}${row.currentUnit}`}
                    </div>
                  </td>
                  <td className="px-2 py-2 text-right align-top sm:px-3">
                    {row.baseline?.unavailableReason ? (
                      <div className="max-w-72 text-xs leading-snug text-text-muted">
                        {row.baseline.unavailableReason}
                      </div>
                    ) : (
                      <>
                        {range && range !== '—' && (
                          <div className="font-medium tabular-nums text-text-secondary">{range}</div>
                        )}
                        {!range || range === '—' ? (
                          <div className="font-medium tabular-nums text-text-secondary">—</div>
                        ) : null}
                        {primaryStatus && (
                          <div
                            className={cn(
                              'mt-0.5 inline-flex items-center justify-end gap-1 text-sm font-medium',
                              toneText[primaryStatus.tone],
                            )}
                          >
                            <ToneIcon tone={primaryStatus.tone} className="h-3 w-3" />
                            {diff ? primaryStatus.text : `${primaryStatus.text} for your age`}
                          </div>
                        )}
                        {diff && age && (
                          <div className={cn('mt-0.5 text-sm font-medium', toneText[age.tone])}>
                            {age.text} for your age
                          </div>
                        )}
                        {/* Batch 230: the population frame for a row whose age
                            comparison does not come through `ageComparison.rows`
                            (REM). Rendered with the band's own numbers, so "in
                            range" above it can only mean the personal range. */}
                        {ageFrame && (
                          <div
                            className={cn(
                              'mt-0.5 inline-flex items-center justify-end gap-1 text-sm font-medium',
                              toneText[ageFrame.tone],
                            )}
                          >
                            <ToneIcon tone={ageFrame.tone} className="h-3 w-3" />
                            {ageFrame.descriptor} ({fmt(ageFrame.bandLow)}–
                            {fmt(ageFrame.bandHigh)}
                            {ageFrame.unit ?? ''})
                          </div>
                        )}
                      </>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {reliabilityNote && (
        <p className="text-sm text-text-muted">
          HRV &amp; SpO₂ baselines use readings from after the strap was re-fitted (11 Jun); earlier
          nights are excluded.
        </p>
      )}
      {hasAge && (
        <p className="text-sm text-text-muted">
          “vs your age” compares you with the general-population average for{' '}
          {age.ageBand ? `the typical ${age.ageBand} year-old` : 'your age and sex'} — a rough
          guide, not medical advice.
        </p>
      )}
    </div>
  );
}

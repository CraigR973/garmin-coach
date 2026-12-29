import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DailyLoopEnvelope } from '@/hooks/useDailyLoop';
import { markSleepReviewed } from '@/lib/sleepReview';
import { DashboardPage } from './DashboardPage';

const apiFetchMock = vi.fn();
let onlineStatus = true;

vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
  },
}));

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    player: {
      id: '11111111-1111-4111-8111-111111111111',
      displayName: 'Mark',
      role: 'player',
      timezone: 'Europe/London',
    },
  }),
}));

vi.mock('@/hooks/useOnlineStatus', () => ({
  useOnlineStatus: () => onlineStatus,
}));

// Batch 313: the calls the server stores with each morning, in the signed-off words
// (docs/drafts/2026-10-04-morning-call-wording.md). Home renders them word for word.
const GREEN_LIGHT_CALL = {
  state: 1,
  key: 'green_light',
  headline: 'Green light',
  line: "You're recovered. Today's session is on as written. Make it count.",
  reading: 'recovered',
  readingWords: 'Recovered',
  look: 'go',
};
const OFF_THE_BIKE_CALL = {
  state: 11,
  key: 'off_the_bike',
  headline: 'Take today off the bike',
  line: "This morning's readings rule out riding today.",
  reading: 'some_fatigue',
  readingWords: 'Some fatigue',
  look: 'warning',
};
const RECOVERY_DAY_CALL = {
  state: 8,
  key: 'recovery_day',
  headline: 'Recovery day',
  line: "Your body's still recovering. The hard session will do more for you on a fresher day — today, rest or an easy spin.",
  reading: 'still_recovering',
  readingWords: 'Still recovering',
  look: 'recover',
};
const HOLIDAY_CALL = {
  state: 15,
  key: 'holiday',
  headline: 'Holiday',
  line: "Enjoy the break. The plan picks up when you're home.",
  reading: 'recovered',
  readingWords: 'Recovered',
  look: 'recover',
};
const GREEN_LIGHT_LINE = "Good morning, Mark. You're recovered. Today's session is on as written. Make it count.";

const baseSnapshot: DailyLoopEnvelope = {
  data: {
    subjectDate: '2026-06-20',
    timezone: 'Europe/London',
    hostedTtsConsent: false,
    holiday: {
      isActive: false,
      awayTonight: false,
      activeWindow: null,
    },
    morningAnalysis: {
      id: '22222222-2222-4222-8222-222222222222',
      generatedAtUtc: '2026-06-20T06:35:00Z',
      verdict: 'green',
      promptVersion: 'morning-v1',
      modelName: 'claude-sonnet-4-6',
      outputMarkdown: '**Green light**',
      todaysCall: GREEN_LIGHT_CALL,
      planAdjustments: ['Keep the scheduled ride.'],
      reasons: ['Sleep and HRV are in range.'],
      readinessInterpretation: 'load_driven',
      todayActions: [],
      thermalReview: {},
      metricsVsBaselines: [
        {
          metricKey: 'hrv_7_day_avg_ms',
          label: 'HRV (7-day)',
          currentValue: 50,
          baselineMedian: 49,
          lowerQuartile: 43,
          upperQuartile: 57,
          sampleCount: 14,
          excludedSampleCount: 70,
          reliabilityStartDate: '2026-06-11',
        },
      ],
      ageComparison: {
        age: 57,
        ageBand: '50–59',
        fitnessAge: 48,
        fitnessAgeDelta: 9,
        fitnessAgeTone: 'good',
        sleepRows: [],
        rows: [
          {
            metricKey: 'vo2max',
            label: 'VO₂max',
            value: 54,
            unit: '',
            ageAverage: 31,
            ageBand: '50–59',
            betterDirection: 'higher',
            tone: 'good',
            descriptor: 'Much better than average',
            bandLow: null,
            bandHigh: null,
            garminTargetLow: null,
            garminTargetHigh: null,
          },
        ],
      },
    },
    dailyMetrics: {
      id: '33333333-3333-4333-8333-333333333333',
      userId: '11111111-1111-4111-8111-111111111111',
      calendarDate: '2026-06-20',
      recordedAtUtc: '2026-06-20T06:20:00Z',
      readinessScore: 72,
      readinessLevel: 'Ready',
      readinessSleepScore: 78,
      recoveryTimeMin: 180,
      acuteLoad: 640,
      trainingStatus: 'productive',
      hrvLastNightAvgMs: 50,
      hrvWeeklyAvgMs: 48,
      hrvStatus: 'balanced',
      hrvBaselineLowMs: 43,
      hrvBaselineHighMs: 57,
      restingHeartRateBpm: 45,
      stressAvg: 21,
      bodyBatteryCharged: 63,
      bodyBatteryDrained: 19,
      bodyBatteryEnd: 79,
      weightKg: 78.4,
      vo2max: 54,
    },
    sleep: {
      id: '44444444-4444-4444-8444-444444444444',
      userId: '11111111-1111-4111-8111-111111111111',
      calendarDate: '2026-06-20',
      sleepStartUtc: '2026-06-19T22:15:00Z',
      sleepEndUtc: '2026-06-20T06:15:00Z',
      score: 70,
      ageAdjustedScore: 74,
      qualifier: 'Good',
      durationSec: 28800,
      deepSleepSec: 5400,
      lightSleepSec: 13200,
      remSleepSec: 5400,
      awakeSleepSec: 1800,
      unmeasurableSleepSec: 0,
      averageSpo2Pct: 96.4,
      lowestSpo2Pct: 93.8,
      averageRespiration: 13.4,
      restingHeartRateBpm: 45,
      avgOvernightHrvMs: 50,
      hrvStatus: 'balanced',
      avgSleepStress: 12.2,
      restlessMomentsCount: 3,
      bodyBatteryChange: 55,
      factorsJson: {},
    },
    manualEntry: null,
    postWorkoutAnalyses: [],
    postFlexibilityAnalyses: [],
    postStrengthAnalyses: [],
    postWalkAnalyses: [],
    plannedWorkouts: [
      {
        id: '55555555-5555-4555-8555-555555555555',
        userId: '11111111-1111-4111-8111-111111111111',
        planBlockId: null,
        workoutDate: '2026-06-20',
        version: 1,
        title: 'Tempo ride',
        workoutType: 'bike_tempo',
        status: 'planned',
        isActive: true,
        plannedDurationMin: 60,
        intensityTarget: '85-90% FTP',
        structuredWorkout: {},
        source: 'seed',
        adherence: null,
      },
    ],
    thermalState: {
      latestTemperatureC: 17.4,
      targetTemperatureC: 17,
      capturedAtUtc: '2026-06-20T06:25:00Z',
      overnightLowC: 11.2,
      overnightWindMaxMph: 12,
      overnightWindGustMph: 18,
      thermalReview: {},
      fans: [
        {
          id: 'fan-bedroom',
          label: 'Bedroom fan',
          autoEnabled: true,
          autoTarget: true,
          mode: 'control',
          isOn: true,
          speed: 5,
          respondingToC: 20.1,
        },
      ],
    },
    sleepProjection: {
      status: 'fallback',
      tone: 'routine',
      headline: 'Use the usual sleep protocol',
      summary: "There is not enough personal signal from today's training and Mark's measured sleep drivers to change the plan.",
      evidence: [],
      prepActions: [
        'Pre-cool the bedroom toward 17C.',
        'Breathing at 20:00, snack by 21:30, seal near 22:00, bed 23:15.',
      ],
      protocol: {
        preCoolTemperatureC: 17,
        coherenceBreathingTime: '20:00',
        latestSnackTime: '21:30',
        sealTargetTime: '22:00',
        bedtime: '23:15',
      },
    },
    dataQualityWarnings: [],
    walkingBrief: {
      asOfDate: '2026-06-20',
      window4w: { sessionCount: 6, totalDistanceM: 18500, totalDurationMin: 250, sessionsPerWeek: 1.5 },
      window12w: { sessionCount: 18, totalDistanceM: 52000, totalDurationMin: 720, sessionsPerWeek: 1.5 },
      recentSessions: [],
      trend: 'stable',
      trendReason: 'Frequency holding at ~1.5/wk over 28 days.',
    },
    breathworkBrief: {
      asOfDate: '2026-06-20',
      window4w: { sessionCount: 18, totalDurationMin: 54, sessionsPerWeek: 4.5 },
      window12w: { sessionCount: 54, totalDurationMin: 162, sessionsPerWeek: 4.5 },
      recentSessions: [],
      trend: 'stable',
      trendReason: 'Frequency holding at ~4.5/wk over 28 days.',
    },
  },
  meta: {
    generatedAtUtc: '2026-06-20T06:40:00Z',
  },
  errors: [],
};

function buildSnapshot(mutator?: (snapshot: DailyLoopEnvelope) => void) {
  const snapshot = JSON.parse(JSON.stringify(baseSnapshot)) as DailyLoopEnvelope;
  mutator?.(snapshot);
  return snapshot;
}

const overnightSnapshot = {
  data: {
    night: '2026-06-19',
    timezone: 'Europe/London',
    windowStartUtc: '2026-06-19T20:30:00Z',
    windowEndUtc: '2026-06-20T08:00:00Z',
    thresholds: { onC: 19.5, criticalC: 20.0, coldC: 18, warmC: 24 },
    temperature: [{ t: '2026-06-19T22:00:00Z', c: 20.4 }],
    fan: [],
    sleep: null,
    summary: {
      minTempC: 19,
      maxTempC: 21,
      fanRanMinutes: 210,
      peakSpeed: 5,
      warningMinutes: 210,
      criticalMinutes: 60,
      roomVerdict: 'red',
      warmMinutes: 60,
      coldMinutes: 0,
      roomFeel: 'warm',
    },
    nights: ['2026-06-19'],
  },
  meta: { generatedAtUtc: '2026-06-20T08:05:00Z' },
  errors: [],
};

const postRideSnapshot = () =>
  buildSnapshot((snapshot) => {
    snapshot.data.postWorkoutAnalyses = [
      {
        id: '66666666-6666-4666-8666-666666666666',
        activityId: '77777777-7777-4777-8777-777777777777',
        activityName: 'Tempo ride',
        activityType: 'indoor_cycling',
        generatedAtUtc: '2026-06-20T12:20:00Z',
        promptVersion: 'post-workout-v1',
        modelName: 'claude-sonnet-4-6',
        outputMarkdown: '**Recovery protocol:** refuel within 20 minutes.',
        recoveryDecision: { excluded: false, status: 'ready_for_review' },
        timeSeriesSummary: { power: { avg: 220 } },
        intervals: [],
        execution: {},
        tomorrowImpact: 'Easy endurance tomorrow.',
        postRideCheckIn: null,
      },
    ];
  });

const postRideWithIntervalsSnapshot = () =>
  buildSnapshot((snapshot) => {
    snapshot.data.postWorkoutAnalyses = [
      {
        id: '66666666-6666-4666-8666-666666666666',
        activityId: '77777777-7777-4777-8777-777777777777',
        activityName: 'Sweet spot ride',
        activityType: 'indoor_cycling',
        generatedAtUtc: '2026-06-20T12:20:00Z',
        promptVersion: 'post-workout-analysis-v2-2026-07-03',
        modelName: 'claude',
        outputMarkdown: '**Rating:** strong, held the work on target.',
        recoveryDecision: { excluded: false, status: 'ready_for_review' },
        timeSeriesSummary: { power: { avg: 210 } },
        intervals: [
          { index: 0, label: 'Warm-up', role: 'warmup', durationSec: 600, adherence: null, fade: null },
          {
            index: 1,
            label: 'Sweet spot',
            role: 'work',
            durationSec: 1200,
            pctFtp: 91,
            normalizedPowerWatts: 255,
            targetPctFtpLow: 91,
            targetPctFtpHigh: 91,
            adherence: 'on',
            fade: false,
          },
        ],
        execution: { hasPlan: true, workIntervalCount: 1 },
        tomorrowImpact: 'Easy endurance tomorrow.',
        postRideCheckIn: null,
      },
    ];
  });

function renderPage(snapshot = baseSnapshot) {
  apiFetchMock.mockClear(); // isolate each test's call history (negative assertions)
  apiFetchMock.mockImplementation((path: string) => {
    if (path === '/api/v1/daily-loop') {
      return Promise.resolve(snapshot);
    }
    if (path.startsWith('/api/v1/bedroom/overnight')) {
      return Promise.resolve(overnightSnapshot);
    }
    if (path.endsWith('/interval-editor')) {
      return Promise.resolve(intervalEditorSnapshot);
    }
    if (path.endsWith('/interval-editor/preview')) {
      return Promise.resolve({
        data: { wholeSessionVo2Minutes: 0 },
        meta: { generatedAtUtc: '2026-06-20T06:45:00Z' },
        errors: [],
      });
    }
    if (path.includes('/api/v1/workout-delivery/planned-workouts/')) {
      return Promise.resolve({ data: { proposals: [] }, meta: { generatedAtUtc: '2026-06-20T06:45:00Z' }, errors: [] });
    }
    if (path.includes('/api/v1/plan-actions/quick-add-options?category=')) {
      return Promise.resolve({
        data: {
          category: 'cycle',
          options: [
            {
              subtype: 'endurance',
              label: 'Endurance',
              defaultDurationMin: 45,
              minDurationMin: 20,
              maxDurationMin: 90,
            },
            {
              subtype: 'sweet_spot',
              label: 'Sweet Spot',
              defaultDurationMin: 40,
              minDurationMin: 25,
              maxDurationMin: 75,
            },
          ],
        },
        meta: { generatedAtUtc: '2026-06-20T06:45:00Z' },
        errors: [],
      });
    }
    if (path.includes('/api/v1/plan-actions/')) {
      return Promise.resolve({ data: {}, meta: { generatedAtUtc: '2026-06-20T06:45:00Z' }, errors: [] });
    }
    if (path.includes('/api/v1/briefs/') && path.endsWith('/messages')) {
      return Promise.resolve({ data: [], meta: { generatedAtUtc: '2026-06-20T12:25:00Z' }, errors: [] });
    }
    if (path.includes('/post-ride-check-in')) {
      return Promise.resolve(snapshot);
    }
    if (path.includes('/planned-workouts/') && path.includes('/adherence')) {
      return Promise.resolve(snapshot);
    }
    return Promise.reject(new Error(`Unexpected request: ${path}`));
  });

  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const WORKOUT_ID = '55555555-5555-4555-8555-555555555555';
const intervalEditorSnapshot = {
  data: {
    plannedWorkoutId: WORKOUT_ID,
    current: {
      repeat: 5,
      work: { durationSec: 120, powerPct: 120, cadenceRpm: 95 },
      rest: { durationSec: 120, powerPct: 60, cadenceRpm: null },
    },
    changeTo: {
      repeat: 5,
      work: { durationSec: 90, powerPct: 108, cadenceRpm: 95 },
      rest: { durationSec: 90, powerPct: 54, cadenceRpm: null },
    },
    presets: {
      keep: {
        repeat: 5,
        work: { durationSec: 120, powerPct: 120, cadenceRpm: 95 },
        rest: { durationSec: 120, powerPct: 60, cadenceRpm: null },
      },
      scale: {
        repeat: 5,
        work: { durationSec: 90, powerPct: 108, cadenceRpm: 95 },
        rest: { durationSec: 90, powerPct: 54, cadenceRpm: null },
      },
      sweetSpot: {
        repeat: 3,
        work: { durationSec: 600, powerPct: 90, cadenceRpm: 95 },
        rest: { durationSec: 300, powerPct: 55, cadenceRpm: 75 },
      },
      zoneTwo: {
        repeat: 1,
        work: { durationSec: 2700, powerPct: 65, cadenceRpm: 95 },
        rest: { durationSec: 0, powerPct: 55, cadenceRpm: null },
      },
    },
    fixedSteps: [
      { index: 0, label: 'Warm-up ramp', role: 'warmup' },
      { index: 1, label: 'Primer', role: 'primer' },
      { index: 5, label: 'Cool-down ramp', role: 'cooldown' },
    ],
  },
  meta: { generatedAtUtc: '2026-07-24T13:00:00Z' },
  errors: [],
};

beforeEach(() => {
  // Freeze the wall-clock to a deterministic *daytime* instant. Section ordering
  // and which section is expanded depend on isEveningNow() (getHours() >= 20), so
  // without this the daytime-layout tests below fail whenever the suite happens to
  // run after 20:00 local. Only Date is faked, so userEvent's real setTimeout
  // delays still work; the one evening test overrides this with its own 21:30.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-06-20T09:00:00'));
  // The morning "review last night's sleep" rung completes off a per-day
  // localStorage flag — clear it so each test starts pre-review (the default).
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  onlineStatus = true;
});

describe('DashboardPage', () => {
  it('keeps Home visible when a stale response loses the bedroom section', async () => {
    const snapshot = buildSnapshot();
    delete (snapshot.data as { thermalState?: unknown }).thermalState;
    renderPage(snapshot);

    expect(await screen.findByText('Green light')).toBeTruthy();
    expect(screen.queryByText("Today's brief couldn't load")).toBeNull();
    expect(screen.getByText("Couldn't load bedroom data")).toBeTruthy();
    expect(screen.queryByText(/invalid_type/)).toBeNull();
  });

  it('keeps Home visible when a newer brief status cannot be parsed', async () => {
    const snapshot = buildSnapshot();
    snapshot.data.briefGeneration = { status: 'queued', reason: null } as never;
    renderPage(snapshot);

    expect(await screen.findByText('Green light')).toBeTruthy();
    expect(screen.getByText("Brief status couldn't load")).toBeTruthy();
    expect(screen.queryByText(/invalid_enum_value/)).toBeNull();
  });

  it('shows the sleep section error before a brief when a stale response omits sleep', async () => {
    const snapshot = buildSnapshot();
    snapshot.data.morningAnalysis = null;
    delete (snapshot.data as { sleep?: unknown }).sleep;
    renderPage(snapshot);

    expect(await screen.findByRole('region', { name: 'Say good morning' })).toBeTruthy();
    expect(screen.getByText("Couldn't load sleep data")).toBeTruthy();
    expect(screen.queryByText("Today's brief couldn't load")).toBeNull();
  });

  it('pre-ride expands Today and keeps every other section collapsed-but-present', async () => {
    renderPage();

    // Today is the primary → expanded: its body controls are live.
    expect(await screen.findByText('Cycle day')).toBeTruthy();
    expect(screen.getByText(GREEN_LIGHT_LINE)).toBeTruthy();
    expect(screen.getByText('Tempo ride')).toBeTruthy();
    // Batch 54: one primary (Edit) + one secondary (Swap day) visible directly;
    // Skip is tucked into the "More options" overflow.
    expect(screen.getByRole('button', { name: /^edit$/i })).toBeTruthy();
    expect(screen.getByRole('button', { name: /swap day/i })).toBeTruthy();
    expect(screen.getByRole('button', { name: /more options/i })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^skip$/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /approve & upload/i })).toBeNull();
    // Batch 50: the call renders once (the hero) — the duplicated Today header badge
    // was dropped. Batch 313: it is today's call, never a colour.
    expect(screen.getAllByText('Green light').length).toBe(1);
    expect(screen.queryByText('Good to go')).toBeNull();
    // Batch 115: the greeting/verdict line is folded into VerdictHero itself —
    // no separate paragraph restating it above the hero.
    expect(screen.getAllByText(GREEN_LIGHT_LINE).length).toBe(1);

    // Object permanence: the other sections are present but collapsed — their
    // summaries are in the DOM, their (lazy) bodies are not.
    expect(screen.getByText("Last night's sleep")).toBeTruthy();
    expect(screen.getByText(/8h 0m asleep/)).toBeTruthy();
    expect(screen.getByText('Tonight')).toBeTruthy();
    expect(screen.getByText('Bedroom')).toBeTruthy();
    expect(screen.getByText(/Indoor 17\.4°C/)).toBeTruthy();
    // Collapsed → the Last night body (comparison table, /brief link, overnight
    // glance) has not mounted yet, so the bedroom-overnight query stays lazy.
    expect(screen.queryByText(/23 above/)).toBeNull();
    expect(screen.queryByRole('link', { name: /full morning brief/i })).toBeNull();
    expect(screen.queryByTestId('overnight-room-verdict-badge')).toBeNull();
    // No ride analysed today → the ride-only sections aren't in the list at all.
    expect(screen.queryByText('After your ride')).toBeNull();
    expect(screen.queryByText('Tomorrow')).toBeNull();
  });

  // Batch 317: the stored one-line reason, with his numbers, shows under the call.
  it('shows why under the call, in his numbers (Batch 317)', async () => {
    const reason =
      'One thing is clearly off: your HRV has been well below your usual this week (39 ms against 46).';
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis!.verdictSummary = reason;
      }),
    );

    expect((await screen.findByTestId('call-reason')).textContent).toBe(reason);
  });

  it('shows no reason under the insufficient-data message (Batch 317)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis!.verdictSummary = 'Your numbers are all within your usual range.';
        snapshot.data.morningAnalysis!.acutePhysiology = {
          status: 'clear',
          standingLine: 'Standing line.',
          requiresBikeRest: false,
          triggeredSignals: [],
          dataSufficiency: {
            status: 'insufficient_data',
            message: 'Not enough overnight data to judge today.',
            missingRows: ['sleep'],
          },
          escalations: [],
        };
      }),
    );

    expect(await screen.findByText(/Not enough overnight data to judge today\./)).toBeTruthy();
    expect(screen.queryByTestId('call-reason')).toBeNull();
  });

  it('surfaces the deterministic acute rest instruction on Home (Batch 246)', async () => {
    const withAcuteBoundary = buildSnapshot((snapshot) => {
      snapshot.data.morningAnalysis!.verdict = 'amber';
      snapshot.data.morningAnalysis!.todaysCall = OFF_THE_BIKE_CALL;
      snapshot.data.morningAnalysis!.acutePhysiology = {
        status: 'triggered',
        standingLine:
          "This read comes from your watch and your room sensors. It can't see how you actually feel — if those two disagree, trust yourself.",
        requiresBikeRest: true,
        triggeredSignals: ['overnight_hrv'],
        dataSufficiency: { status: 'sufficient', message: null, missingRows: [] },
        escalations: [
          {
            kind: 'overnight_hrv',
            message:
              'Your overnight HRV is 28 ms this morning against a usual 47 ms. Take today off the bike.',
          },
        ],
      };
    });

    renderPage(withAcuteBoundary);

    expect(await screen.findByText('Take today off the bike')).toBeTruthy();
    expect(screen.getByText("This morning's readings rule out riding today.")).toBeTruthy();
    const alert = screen.getByRole('alert');
    expect(within(alert).getByText('Why this needs rest')).toBeTruthy();
    expect(within(alert).getByText(/overnight HRV is 28 ms/i)).toBeTruthy();
  });

  it('invites a check-in with the "say good morning" CTA when no brief exists yet (Batch 85)', async () => {
    const noBrief = JSON.parse(JSON.stringify(baseSnapshot)) as DailyLoopEnvelope;
    noBrief.data.morningAnalysis = null;
    renderPage(noBrief);

    // The verdict slot invites him to generate today's brief rather than showing a
    // pending verdict — the read no longer lands on its own (Batch 85).
    expect(await screen.findByRole('region', { name: 'Say good morning' })).toBeTruthy();
    const cta = screen.getByRole('link', { name: /get today's brief/i });
    expect(cta.getAttribute('href')).toBe('/check-in');
    expect(screen.getByText(/your overnight data's already in/i)).toBeTruthy();
    expect(screen.queryByText('Good to go')).toBeNull();
  });

  it('promises to sync instead of claiming unsynced overnight data is already in', async () => {
    const noInputs = JSON.parse(JSON.stringify(baseSnapshot)) as DailyLoopEnvelope;
    noInputs.data.morningAnalysis = null;
    noInputs.data.dailyMetrics = null;
    noInputs.data.sleep = null;
    renderPage(noInputs);

    expect(await screen.findByText(/sync your overnight data before i read your day/i)).toBeTruthy();
    expect(screen.queryByText(/your overnight data's already in/i)).toBeNull();
  });

  it('shows a "writing your brief" state, not the check-in CTA, once he has checked in but the brief is still pending (Batch 114)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis = null;
        snapshot.data.manualEntry = {
          id: '12121212-1212-4121-8121-121212121212',
          userId: '11111111-1111-4111-8111-111111111111',
          entryDate: '2026-06-20',
          entryAtUtc: '2026-06-20T07:00:00Z',
          actualWorkoutJson: {},
          supplementsJson: {},
          foodJson: {},
        };
      }),
    );

    // The Batch 97 async window (checked in, background brief still generating)
    // must not still invite a check-in that already happened.
    expect(await screen.findByRole('region', { name: 'Generating your brief' })).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'Say good morning' })).toBeNull();
    expect(screen.queryByRole('link', { name: /get today's brief/i })).toBeNull();
  });

  it('shows a retryable failure CTA, not the "writing your brief" spinner, when generation failed (Batch 141)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis = null;
        snapshot.data.briefGeneration = { status: 'failed', reason: 'billing' };
      }),
    );

    // A failed generation is a retryable error here, not an endless spinner, and it
    // outranks the "generating" state (a failure always has a check-in behind it).
    expect(await screen.findByRole('region', { name: 'Brief generation failed' })).toBeTruthy();
    const retry = screen.getByRole('link', { name: /try again/i });
    expect(retry.getAttribute('href')).toBe('/check-in');
    expect(screen.queryByRole('region', { name: 'Generating your brief' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Say good morning' })).toBeNull();
  });

  // Batch 302: the colour, the notices, the plan lines and Today's actions are stored
  // before the paid brief is written, so Home shows them while it is being written and
  // when it did not finish. On `main` a morning with no brief had no colour either.
  function gradedSnapshot(
    status: 'generating' | 'failed',
    mutator?: (snapshot: DailyLoopEnvelope) => void,
  ) {
    return buildSnapshot((snapshot) => {
      snapshot.data.gradedMorning = {
        ...snapshot.data.morningAnalysis!,
        verdict: 'red',
        modelName: null,
        outputMarkdown: '',
        reasons: ['A head cold: easy riding at most.'],
        todaysCall: RECOVERY_DAY_CALL,
        todayActions: [{ kind: 'thermal', title: 'Pre-cool the bedroom', href: '/sleep' }],
      };
      snapshot.data.morningAnalysis = null;
      snapshot.data.briefGeneration = {
        status,
        reason: status === 'failed' ? 'billing' : null,
      };
      mutator?.(snapshot);
    });
  }

  it('shows the colour and the day\'s actions while the brief is still being written (Batch 302)', async () => {
    renderPage(gradedSnapshot('generating'));

    const hero = await screen.findByRole('region', { name: "Today's call" });
    expect(within(hero).getByText('Recovery day')).toBeTruthy();
    expect(within(hero).getByText('Still recovering')).toBeTruthy();
    expect(within(hero).queryByText('Rest or substitute')).toBeNull();
    const card = screen.getByRole('status', { name: 'Writing your brief' });
    expect(card.textContent).toContain(
      "Today's call and your plan are ready above. The written brief lands in a moment.",
    );
    // The actions do not wait for the brief, and there is no brief to open yet.
    expect(within(screen.getByTestId('today-actions')).getByText('Pre-cool the bedroom')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /your morning brief is ready/i })).toBeNull();
    // None of the three no-morning states: he has a morning.
    expect(screen.queryByRole('region', { name: 'Generating your brief' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Say good morning' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Brief generation failed' })).toBeNull();
  });

  it('keeps the colour when the brief did not finish, and tries again without saving a check-in (Batch 302)', async () => {
    const failed = gradedSnapshot('failed');
    renderPage(failed);
    const base = apiFetchMock.getMockImplementation()!;
    let retried = false;
    apiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/api/v1/daily-loop/2026-06-20/brief/retry') {
        retried = true;
        return Promise.resolve(gradedSnapshot('generating'));
      }
      // Once the retry is accepted the server says a brief is on its way.
      if (path === '/api/v1/daily-loop' && retried) {
        return Promise.resolve(gradedSnapshot('generating'));
      }
      return base(path, init);
    });

    const hero = await screen.findByRole('region', { name: "Today's call" });
    expect(within(hero).getByText('Recovery day')).toBeTruthy();
    const card = screen.getByRole('status', { name: 'Written brief did not finish' });
    expect(card.textContent).toContain("Couldn't finish your written brief");
    expect(card.textContent).toContain(
      "Today's call and your plan above are complete without it. Your check-in is saved.",
    );
    expect(screen.getByTestId('today-actions')).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'Brief generation failed' })).toBeNull();

    await userEvent.setup().click(within(card).getByRole('button', { name: 'Try again' }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith('/api/v1/daily-loop/2026-06-20/brief/retry', {
        method: 'POST',
      }),
    );
    // The reply says a brief is on its way, and Home says so at once.
    expect(await screen.findByRole('status', { name: 'Writing your brief' })).toBeTruthy();
    // It asked for the brief and saved nothing of his.
    expect(
      apiFetchMock.mock.calls.some(
        ([path, init]) => String(path).includes('/manual-entry') || init?.method === 'PUT',
      ),
    ).toBe(false);
  });

  it('asks the symptom question on Home and answers it in one tap, for today (Batch 303)', async () => {
    const asking: DailyLoopEnvelope = structuredClone(baseSnapshot);
    Object.assign(asking.data.morningAnalysis!, {
      verdict: 'amber',
      notesAsk: true,
      notesAskWords: 'heartburn',
      notesAskEases: true,
    });
    renderPage(asking);
    const base = apiFetchMock.getMockImplementation()!;
    apiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/api/v1/daily-loop/2026-06-20/symptom-answer') return Promise.resolve(asking);
      return base(path, init);
    });

    const question = await screen.findByRole('group', { name: 'Any symptoms since your last check-in, including on a ride?' });
    // Home is told the question is holding the hard session, and says so.
    expect(
      screen.getByText(
        'Your note mentions “heartburn”. Until you answer, today’s hard session is an easy ride.',
      ),
    ).toBeTruthy();

    await userEvent.setup().click(within(question).getByRole('button', { name: /^None/ }));

    // The answer goes to the day Home is showing, as an answer and not a save.
    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith('/api/v1/daily-loop/2026-06-20/symptom-answer', {
        method: 'POST',
        body: JSON.stringify({ answer: 'none' }),
      }),
    );
    expect(
      apiFetchMock.mock.calls.some(
        ([path, init]) => String(path).includes('/manual-entry') || init?.method === 'PUT',
      ),
    ).toBe(false);
    expect(await screen.findByText('Thanks. Updating today’s call.')).toBeTruthy();
  });

  it('asks afresh when the regraded morning has a question of its own (Batch 303)', async () => {
    // He answers, and the morning that comes back asks again (a note he rewrote, say).
    // The card belongs to one stored morning, so the new question is not shown as answered.
    const asking: DailyLoopEnvelope = structuredClone(baseSnapshot);
    Object.assign(asking.data.morningAnalysis!, { notesAsk: true, notesAskWords: 'heartburn' });
    const askingAgain: DailyLoopEnvelope = structuredClone(asking);
    Object.assign(askingAgain.data.morningAnalysis!, {
      id: '99999999-9999-4999-8999-999999999999',
      notesAskWords: 'a bit of a temperature',
    });
    renderPage(asking);
    const base = apiFetchMock.getMockImplementation()!;
    let answered = false;
    apiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/api/v1/daily-loop/2026-06-20/symptom-answer') {
        answered = true;
        return Promise.resolve(asking);
      }
      if (path === '/api/v1/daily-loop' && answered) return Promise.resolve(askingAgain);
      return base(path, init);
    });

    const question = await screen.findByRole('group', { name: 'Any symptoms since your last check-in, including on a ride?' });
    await userEvent.setup().click(within(question).getByRole('button', { name: /^None/ }));
    expect(await screen.findByText('Thanks. Updating today’s call.')).toBeTruthy();

    // Three seconds later Home finds the regraded morning, and its question.
    await waitFor(
      () => expect(screen.getByText(/Your note mentions “a bit of a temperature”/)).toBeTruthy(),
      { timeout: 6000 },
    );
    const again = screen.getByRole('group', { name: 'Any symptoms since your last check-in, including on a ride?' });
    for (const button of within(again).getAllByRole('button')) {
      expect((button as HTMLButtonElement).disabled).toBe(false);
      expect(button.getAttribute('aria-pressed')).toBe('false');
    }
    expect(screen.queryByText('Thanks. Updating today’s call.')).toBeNull();
  }, 10_000);

  it('says his note was not read on a morning graded without it (Batch 302)', async () => {
    renderPage(
      gradedSnapshot('failed', (snapshot) => {
        snapshot.data.gradedMorning!.notesReadingStatus = 'failed';
      }),
    );

    expect(
      await screen.findByText(
        "I couldn't read your note this morning, so today's call comes from your numbers and your answers alone.",
      ),
    ).toBeTruthy();
  });

  it('offers no retry on a morning from an earlier day (Batch 302)', async () => {
    renderPage(
      gradedSnapshot('failed', (snapshot) => {
        snapshot.data.subjectDate = '2026-06-19';
      }),
    );

    const card = await screen.findByRole('status', { name: 'Written brief did not finish' });
    expect(within(card).queryByRole('button', { name: 'Try again' })).toBeNull();
  });

  it('keeps raw last-night sleep off Home before today\'s brief exists (Batch 95/103)', async () => {
    // Rest-day phase primary would otherwise be `lastNight` — before a brief
    // exists that would pre-empt the coached read with an un-narrated snapshot.
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis = null;
        snapshot.data.plannedWorkouts = [];
      }),
    );

    expect(await screen.findByRole('region', { name: 'Say good morning' })).toBeTruthy();
    // Batch 103 tightens this further: the raw sleep section stays off Home
    // entirely until a check-in/brief exists.
    expect(screen.queryByText("Last night's sleep")).toBeNull();
    expect(screen.queryByText(/23 above/)).toBeNull();
    // Today (Rest day) leads instead.
    expect(screen.getByText('Rest day')).toBeTruthy();

    // The hero is the only CTA in this state.
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
  });

  it('shows only the hero CTA before the brief exists — no duplicate Next strip or last-night section (Batch 103)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis = null;
      }),
    );

    expect(await screen.findByRole('region', { name: 'Say good morning' })).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
    expect(screen.queryByText("Last night's sleep")).toBeNull();
  });

  it('leads an unviewed brief above the Today action cards, including thermal (Batch 96)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis!.todayActions = [
          { kind: 'thermal', title: 'Pre-cool the bedroom', href: '/sleep' },
        ];
      }),
    );

    const cta = await screen.findByRole('link', { name: /your morning brief is ready/i });
    expect(cta.getAttribute('href')).toBe('/brief');
    expect(screen.queryByTestId('today-actions')).toBeNull();
  });

  it('drops the unviewed-brief CTA once the brief has been opened (Batch 96)', async () => {
    localStorage.setItem('coach_brief_reviewed_date', '2026-06-20');
    renderPage();

    await screen.findByText('Cycle day');
    expect(screen.queryByRole('link', { name: /your morning brief is ready/i })).toBeNull();
  });

  it('places sections in the Batch 51 act/context desktop columns without changing the mobile stack', async () => {
    renderPage();
    await screen.findByText('Cycle day');

    // Act lane: today's plan card gets column 1 on md+…
    const todayCard = screen.getByRole('button', { name: /cycle day/i }).closest('#home-section-today');
    expect(todayCard?.className).toContain('md:col-start-1');
    // …context lane: the sleep/bedroom cards get column 2…
    const lastNightCard = screen
      .getByRole('button', { name: /last night's sleep/i })
      .closest('#home-section-lastNight');
    expect(lastNightCard?.className).toContain('md:col-start-2');
    const tonightCard = screen.getByText('Tonight').closest('#home-section-tonight');
    expect(tonightCard?.className).toContain('md:col-start-2');
    const bedroomCard = screen.getByText('Bedroom').closest('#home-section-bedroom');
    expect(bedroomCard?.className).toContain('md:col-start-2');
    // …and every card still shares one `grid-cols-1` container, so mobile
    // renders the exact same single stacked column as before this batch.
    expect(todayCard?.parentElement).toBe(lastNightCard?.parentElement);
    expect(todayCard?.parentElement?.className).toContain('grid-cols-1');
  });

  it('reveals a collapsed section body only when it is expanded (lazy)', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Cycle day');
    expect(screen.queryByText(/23 above/)).toBeNull();
    expect(screen.queryByTestId('overnight-room-verdict-badge')).toBeNull();

    // Tap the collapsed Last-night header → its body mounts.
    await user.click(screen.getByRole('button', { name: /last night's sleep/i }));

    expect(screen.getByText('Status')).toBeTruthy();
    expect(screen.getByText('in range')).toBeTruthy();
    expect(await screen.findByText(/23 above/)).toBeTruthy(); // VO₂max vs age, age-only row
    expect(screen.getByRole('link', { name: /full morning brief/i }).getAttribute('href')).toBe('/brief');
    // Batch 35: the standalone baselines page is retired — no baselines link.
    expect(screen.queryByRole('link', { name: /baselines/i })).toBeNull();
    // The overnight glance (a separate query) only fires now that the body is open.
    expect(await screen.findByText('Last night: 19→21 °C, fan ran 3.5 h (peak speed 5)')).toBeTruthy();
    expect((await screen.findByTestId('overnight-room-verdict-badge')).textContent).toBe('Warm');
  });

  it('renders the personalized sleep projection in Tonight', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.sleepProjection = {
          status: 'personalized',
          tone: 'protect',
          headline: "Protect tonight's wind-down",
          summary: 'A late hard session plus a warm room may make sleep more fragile.',
          evidence: [
            'Latest session started 18:05.',
            'Nights after higher training load average lower sleep scores.',
            'Bedroom is currently 20.1C.',
          ],
          prepActions: [
            'Let Auto manage the pre-cool; check Bedroom if the room is still warm near 22:00.',
            'Bring the wind-down forward: breathing at 20:00 and snack finished by 21:30.',
          ],
          protocol: {
            preCoolTemperatureC: 17,
            coherenceBreathingTime: '20:00',
            latestSnackTime: '21:30',
            sealTargetTime: '22:00',
            bedtime: '23:15',
          },
        };
      }),
    );

    await screen.findByText('Cycle day');
    await user.click(screen.getByRole('button', { name: /tonight/i }));

    expect(screen.getByText("Protect tonight's wind-down")).toBeTruthy();
    expect(screen.getByText(/late hard session/)).toBeTruthy();
    expect(
      screen.getByText(
        "Right now this is based on today's training, your measured sleep drivers, and the room right now.",
      ),
    ).toBeTruthy();
    expect(screen.getByText(/Let Auto manage/)).toBeTruthy();
    expect(screen.getByText('Evidence')).toBeTruthy();
    expect(screen.getByText('Latest session started 18:05.')).toBeTruthy();
  });

  it('renders a flexibility analysis on the Today section', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [
          {
            ...snapshot.data.plannedWorkouts[0],
            title: 'Mobility',
            workoutType: 'mobility',
            plannedDurationMin: 16,
            intensityTarget: 'Easy mobility',
          },
        ];
        snapshot.data.postFlexibilityAnalyses = [
          {
            id: '99999999-9999-4999-8999-999999999999',
            activityId: '99999999-1111-4111-8111-999999999999',
            activityName: 'Evening Mobility Flow',
            activityType: 'other',
            generatedAtUtc: '2026-06-20T08:20:00Z',
            promptVersion: 'post-flexibility-v1',
            modelName: 'claude-sonnet-4-6',
            outputMarkdown: '**Mobility read:** relaxed and consistent.',
            heartRateReview: { avgAboveRestingBpm: 24 },
            consistency: { currentStreak: 3, sessions4w: 18 },
            activityCheckIn: null,
          },
        ];
      }),
    );

    expect(await screen.findByText('Flexibility day')).toBeTruthy();
    expect(screen.getByText('Flexibility read')).toBeTruthy();
    expect(screen.getByText('Evening Mobility Flow')).toBeTruthy();
    expect(screen.getByText('Mobility read:')).toBeTruthy();
    expect(screen.getByText(/relaxed and consistent/i)).toBeTruthy();
    expect(screen.getByText('Advisory')).toBeTruthy();
  });

  it('renders a strength analysis on the Today section', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [
          {
            ...snapshot.data.plannedWorkouts[0],
            title: 'Strength maintenance',
            workoutType: 'strength',
            plannedDurationMin: 30,
            intensityTarget: 'Maintenance',
          },
        ];
        snapshot.data.postStrengthAnalyses = [
          {
            id: '88888888-8888-4888-8888-888888888888',
            activityId: '88888888-1111-4111-8111-888888888888',
            activityName: 'Upper Body Strength',
            activityType: 'strength_training',
            generatedAtUtc: '2026-06-20T08:20:00Z',
            promptVersion: 'post-strength-v1',
            modelName: 'claude-sonnet-4-6',
            outputMarkdown: '**Strength read:** steady work, HR sat low.',
            heartRateReview: { avgAboveRestingBpm: 40 },
            consistency: { sessions4w: 6, trend: 'stable' },
            activityCheckIn: null,
          },
        ];
      }),
    );

    expect(await screen.findByText('Strength read')).toBeTruthy();
    expect(screen.getByText('Upper Body Strength')).toBeTruthy();
    expect(screen.getByText('Strength read:')).toBeTruthy();
    expect(screen.getByText(/steady work/i)).toBeTruthy();
  });

  it('keeps deliberate-walk reads on Today without the walking or breathwork summary cards', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.postWalkAnalyses = [
          {
            id: 'aaaaaaaa-9999-4999-8999-999999999999',
            activityId: 'aaaaaaaa-1111-4111-8111-999999999999',
            activityName: 'Morning Walk',
            activityType: 'walking',
            generatedAtUtc: '2026-06-20T08:40:00Z',
            promptVersion: 'post-walk-v1',
            modelName: 'claude-sonnet-4-6',
            outputMarkdown: '**Walk read:** easy aerobic work.',
            heartRateReview: { avgHeartRateBpm: 104 },
            paceReview: { avgPaceMinPerKm: 10.2 },
            activeRecoveryContext: { deliberateWalkCount: 1 },
            activityCheckIn: null,
          },
        ];
      }),
    );

    expect(await screen.findByText('Walk read')).toBeTruthy();
    expect(screen.queryByText('Walking base')).toBeNull();
    expect(screen.queryByText('Breathwork rhythm')).toBeNull();
    expect(screen.getByText('Morning Walk')).toBeTruthy();
    expect(screen.getByText('Walk read:')).toBeTruthy();
  });

  it('edits the interval set and approves the exact work/rest block', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole('button', { name: /^edit$/i }));
    expect(await screen.findByText('Change the interval set')).toBeTruthy();
    expect(screen.getByText('Warm-up ramp')).toBeTruthy();
    expect(screen.getByText('Cool-down ramp')).toBeTruthy();

    await user.click(screen.getByRole('button', { name: /sweet spot/i }));
    const restCadence = screen.getByLabelText('Change to rest cadence');
    await user.clear(restCadence);
    await user.type(restCadence, '70');
    await user.click(screen.getByRole('button', { name: /approve & upload to zwift/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/interval-editor/approve`,
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({
            block: {
              repeat: 3,
              work: { durationSec: 600, powerPct: 90, cadenceRpm: 95 },
              rest: { durationSec: 300, powerPct: 55, cadenceRpm: 70 },
            },
          }),
        }),
      );
    });
  });

  it('opens the quick-add picker on Home and posts subtype plus duration', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole('button', { name: /^cycle$/i }));

    expect(await screen.findByText('Add a ride')).toBeTruthy();
    expect(screen.getByText('Sweet Spot')).toBeTruthy();

    const durationInput = screen.getAllByRole('spinbutton')[0];
    await user.clear(durationInput);
    await user.type(durationInput, '60');
    await user.click(screen.getByRole('button', { name: /^add$/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        '/api/v1/plan-actions/days/2026-06-20/workouts',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ category: 'cycle', subtype: 'endurance', durationMin: 60 }),
        }),
      );
    });
  });

  it('collapses the Z2 suggestion to one continuous effort with no rest', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole('button', { name: /^edit$/i }));
    await user.click(await screen.findByRole('button', { name: /^z2$/i }));
    expect((screen.getByLabelText('Change to number of intervals') as HTMLInputElement).value).toBe('1');
    expect((screen.getByLabelText('Change to rest minutes') as HTMLInputElement).value).toBe('0');
    expect((screen.getByLabelText('Change to rest seconds') as HTMLInputElement).value).toBe('00');
    await user.click(screen.getByRole('button', { name: /approve & upload to zwift/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/interval-editor/approve`,
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({
            block: {
              repeat: 1,
              work: { durationSec: 2700, powerPct: 65, cadenceRpm: 95 },
              rest: { durationSec: 0, powerPct: 55, cadenceRpm: null },
            },
          }),
        }),
      );
    });
  });

  it('skips today’s session after confirming', async () => {
    const user = userEvent.setup();
    renderPage();

    // Batch 54: Skip lives behind the "More options" overflow menu.
    await user.click(await screen.findByRole('button', { name: /more options/i }));
    await user.click(await screen.findByRole('menuitem', { name: /^skip$/i }));
    await user.click(await screen.findByRole('button', { name: /confirm skip/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/skip`,
        expect.objectContaining({ method: 'POST' }),
      );
    });
  });

  it('shows Remove as a first-class action for a user-added workout', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].source = 'plan_action_add';
      }),
    );

    expect(await screen.findByRole('button', { name: /^remove$/i })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^skip$/i })).toBeNull();
  });

  it('removes an added workout after confirming', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].source = 'plan_action_add';
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_1',
          changed: false,
          adjustment: null,
        };
      }),
    );

    await user.click(await screen.findByRole('button', { name: /^remove$/i }));
    await user.click(await screen.findByRole('button', { name: /confirm remove/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/remove`,
        expect.objectContaining({ method: 'POST' }),
      );
    });
  });

  it('swaps the session to another day', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole('button', { name: /swap day/i }));
    const hint = await screen.findByText('Move this session to:');
    const dayButtons = within(hint.parentElement as HTMLElement).getAllByRole('button');
    await user.click(dayButtons[0]); // first option = the day after subjectDate (2026-06-21)

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/swap`,
        expect.objectContaining({ method: 'POST', body: JSON.stringify({ targetDate: '2026-06-21' }) }),
      );
    });
  });

  it('leads an Amber morning with a one-tap week swap (Batch 66)', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis!.verdict = 'amber';
        snapshot.data.morningAnalysis!.swapSuggestion = {
          hardWorkoutId: WORKOUT_ID,
          hardTitle: 'VO2 Max 30/30',
          hardCategory: 'vo2',
          hardDate: '2026-06-23',
          hardWeekday: 'Tuesday',
          moveToDate: '2026-06-27',
          moveToWeekday: 'Saturday',
          bringForwardTitle: 'Z2 + Neuromuscular',
        };
      }),
    );

    expect(await screen.findByText('Rearrange the week')).toBeTruthy();
    expect(await screen.findByText(/move vo2 max 30\/30 from tuesday to saturday/i)).toBeTruthy();
    await user.click(await screen.findByRole('button', { name: /move it to saturday/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/swap`,
        expect.objectContaining({ method: 'POST', body: JSON.stringify({ targetDate: '2026-06-27' }) }),
      );
    });
  });

  // Batch 335 (UX333-01): Home names the ride Zwift holds when it is not the plan row's.
  // The fixture is a Thursday's Red substitution, carried to Saturday.
  it('names a carried red substitution on Zwift and offers to put the plan back', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_345',
          changed: false,
          adjustment: null,
          liveRide: {
            state: 'not_this_day',
            title: 'Recovery substitution: Sweet Spot (1 × 30 min @ 89%)',
            durationMin: 29,
            topPowerPct: 60,
          },
        };
      }),
    );

    const line = await screen.findByTestId('zwift-ride');
    expect(line.textContent).toContain(
      'On Zwift: “Recovery substitution: Sweet Spot (1 × 30 min @ 89%)”, 29 min, up to 60% FTP.',
    );
    expect(line.textContent).toContain('That is not the ride planned for this day.');
    // 334.5's stopgap is gone: the swap carries the plan ride now.
    expect(screen.queryByText(/ride on Zwift was already changed today/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Swap day' })).toBeTruthy();

    await user.click(screen.getByRole('button', { name: 'Put the planned ride on Zwift' }));
    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/restore-plan-ride`,
        { method: 'POST' },
      ),
    );
  });

  it("names this day's own change on Zwift without a restore", async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_345',
          changed: false,
          adjustment: null,
          liveRide: {
            state: 'changed',
            title: 'Recovery substitution: Tempo ride',
            durationMin: 30,
            topPowerPct: 60,
          },
        };
      }),
    );

    const line = await screen.findByTestId('zwift-ride');
    expect(line.textContent).toBe(
      'On Zwift: “Recovery substitution: Tempo ride”, 30 min, up to 60% FTP.',
    );
    expect(screen.queryByRole('button', { name: 'Put the planned ride on Zwift' })).toBeNull();
  });

  it('says nothing more when Zwift holds the planned ride', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_1',
          changed: false,
          adjustment: null,
          liveRide: { state: 'as_planned', title: 'Tempo ride', durationMin: 60, topPowerPct: 90 },
        };
      }),
    );

    expect(await screen.findByText('Already in Zwift, ready to ride.')).toBeTruthy();
    expect(screen.queryByTestId('zwift-ride')).toBeNull();
  });

  it('says the move and the easier ride are one choice', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_1',
          changed: true,
          adjustment: { verdict: 'Red', changed: true },
        };
        snapshot.data.morningAnalysis!.swapSuggestion = {
          hardWorkoutId: WORKOUT_ID,
          hardTitle: 'Tempo ride',
          hardCategory: 'vo2',
          hardDate: '2026-06-20',
          hardWeekday: 'Saturday',
          moveToDate: '2026-06-21',
          moveToWeekday: 'Sunday',
          bringForwardTitle: 'Easy ride',
        };
      }),
    );

    expect(await screen.findByText('Rearrange the week')).toBeTruthy();
    expect(
      screen.getByText('Or ride the easier version below instead. Taking one takes the other away.'),
    ).toBeTruthy();
  });

  it('shows the coach-changed state and approves the adjustment', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis!.verdict = 'amber';
        snapshot.data.morningAnalysis!.planAdjustments = ['Cut it to 75% and drop the VO2 set.'];
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_1',
          changed: true,
          adjustment: { verdict: 'Amber', changed: true },
        };
      }),
    );

    expect(await screen.findByText('Cut it to 75% and drop the VO2 set.')).toBeTruthy();
    // Batch 54: Manual edit lives behind the "More options" overflow menu
    // alongside Swap day/Skip — Approve is the primary, Ignore the secondary.
    await user.click(screen.getByRole('button', { name: /more options/i }));
    expect(screen.getByRole('menuitem', { name: /manual edit/i })).toBeTruthy();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: /approve & upload/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/approve-adjustment`,
        expect.objectContaining({ method: 'POST' }),
      );
    });
  });

  it('dismisses the coach suggestion with Ignore (no backend call)', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_1',
          changed: true,
          adjustment: { verdict: 'Amber', changed: true },
        };
      }),
    );

    await user.click(await screen.findByRole('button', { name: /ignore/i }));

    // Falls back to the no-changes state; Ignore never hits the backend.
    expect(screen.queryByRole('button', { name: /approve & upload/i })).toBeNull();
    expect(screen.getByRole('button', { name: /^edit$/i })).toBeTruthy();
    expect(apiFetchMock).not.toHaveBeenCalledWith(
      expect.stringContaining('/approve-adjustment'),
      expect.anything(),
    );
  });

  it('renders one Today card for a mixed day with each session scoped independently', async () => {
    const user = userEvent.setup();
    const secondWorkoutId = '99999999-9999-4999-9999-999999999999';
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [
          snapshot.data.plannedWorkouts[0],
          {
            id: secondWorkoutId,
            userId: '11111111-1111-4111-8111-111111111111',
            planBlockId: null,
            workoutDate: '2026-06-20',
            version: 1,
            title: 'Core strength',
            workoutType: 'strength',
            status: 'planned',
            isActive: true,
            plannedDurationMin: 30,
            intensityTarget: null,
            structuredWorkout: {},
            source: 'seed',
            adherence: null,
          },
        ];
      }),
    );

    expect(await screen.findByText('Cycle + Weights day')).toBeTruthy();
    expect(screen.getByText('Tempo ride')).toBeTruthy();
    expect(screen.getByText('Core strength')).toBeTruthy();
    // Batch 50: the call renders once (the hero) — not per session, and no longer
    // duplicated on the Today header.
    expect(screen.getAllByText('Green light').length).toBe(1);
    // Only the bike session gets an Edit control; the strength row has none.
    expect(screen.getAllByRole('button', { name: /^edit$/i }).length).toBe(1);

    const swapButtons = screen.getAllByRole('button', { name: /swap day/i });
    expect(swapButtons.length).toBe(2);
    await user.click(swapButtons[1]); // the second (strength) session's own panel
    const hint = await screen.findByText('Move this session to:');
    const dayButtons = within(hint.parentElement as HTMLElement).getAllByRole('button');
    await user.click(dayButtons[0]);

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${secondWorkoutId}/swap`,
        expect.objectContaining({ method: 'POST', body: JSON.stringify({ targetDate: '2026-06-21' }) }),
      );
    });
    // The first (bike) session's swap panel never opened.
    expect(apiFetchMock).not.toHaveBeenCalledWith(
      `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/swap`,
      expect.anything(),
    );
  });

  it('leads with a non-bike session and offers no Zwift upload', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [
          {
            id: '88888888-8888-4888-8888-888888888888',
            userId: '11111111-1111-4111-8111-111111111111',
            planBlockId: null,
            workoutDate: '2026-06-20',
            version: 1,
            title: 'Strength routine',
            workoutType: 'strength',
            status: 'planned',
            isActive: true,
            plannedDurationMin: 30,
            intensityTarget: null,
            structuredWorkout: {},
            source: 'seed',
            adherence: null,
          },
        ];
      }),
    );

    expect(await screen.findByText('Strength routine')).toBeTruthy();
    expect(screen.getByText('Non-bike session — nothing to upload to Zwift.')).toBeTruthy();
    expect(screen.getByRole('button', { name: /swap day/i })).toBeTruthy();
    expect(screen.getByRole('button', { name: /^skip$/i })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^edit$/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /approve & upload/i })).toBeNull();
  });

  it('offers a minimal check-in before generating a synced strength read', async () => {
    const user = userEvent.setup();
    const workoutId = '88888888-8888-4888-8888-888888888888';
    const activityId = '99999999-9999-4999-8999-999999999999';
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [
          {
            id: workoutId,
            userId: '11111111-1111-4111-8111-111111111111',
            planBlockId: null,
            workoutDate: '2026-06-20',
            version: 1,
            title: 'Dumbbells',
            workoutType: 'strength_maintenance',
            status: 'planned',
            isActive: true,
            plannedDurationMin: 30,
            intensityTarget: null,
            structuredWorkout: {},
            source: 'seed',
            adherence: null,
          },
        ];
        snapshot.data.pendingPostWorkoutActivities = [
          {
            activityId,
            plannedWorkoutId: workoutId,
            activityName: 'Dumbbells',
            activityType: 'strength_training',
            activityKind: 'strength',
            startUtc: '2026-06-20T11:00:00Z',
            durationMin: 31,
            checkIn: null,
          },
        ];
      }),
    );

    expect(await screen.findByText('Synced from Garmin · 31 min')).toBeTruthy();
    expect(screen.queryByLabelText('Legs')).toBeNull();
    await user.type(screen.getByLabelText('Effort (0–10)'), '6');
    await user.type(screen.getByLabelText('Feel'), 'solid');
    await user.type(screen.getByLabelText('Notes or a question'), 'Was that enough volume?');
    await user.click(screen.getByRole('button', { name: /read my workout/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/daily-loop/2026-06-20/activities/${activityId}/post-ride-check-in`,
        expect.objectContaining({
          method: 'PUT',
          body: JSON.stringify({
            subjectiveScore: null,
            rpe: 6,
            feel: 'solid',
            notes: 'Was that enough volume?',
          }),
        }),
      );
    });
  });

  it('post-ride expands After your ride but keeps Today and Last night present', async () => {
    renderPage(postRideSnapshot());

    // After your ride is primary → expanded: its body + check-in form show.
    expect(await screen.findByText('After your ride')).toBeTruthy();
    expect(screen.getByText('How did it feel?')).toBeTruthy();
    // The ride-only sections exist now.
    expect(screen.getByText('Tomorrow')).toBeTruthy();
    expect(screen.getByText('Tonight')).toBeTruthy();
    expect(screen.getByText('Bedroom')).toBeTruthy();

    // Object permanence: Today + Last night are still on Home (collapsed), not gone.
    expect(screen.getByText('Cycle day')).toBeTruthy();
    expect(screen.getByText("Last night's sleep")).toBeTruthy();
    expect(screen.getByText(/8h 0m asleep/)).toBeTruthy(); // collapsed sleep summary
    // Bedroom is collapsed → its fan body has not mounted; the overnight glance
    // (in the collapsed Last-night body) hasn't mounted either.
    expect(screen.queryByText('Bedroom fan')).toBeNull();
    expect(screen.queryByText('Last night: 19→21 °C, fan ran 3.5 h (peak speed 5)')).toBeNull();
  });

  it('shows the interval execution table grading only the work intervals', async () => {
    renderPage(postRideWithIntervalsSnapshot());

    expect(await screen.findByText('Interval execution')).toBeTruthy();
    // The work interval is listed and graded; warm-up is not in the table.
    expect(screen.getByText('20 min Sweet spot')).toBeTruthy();
    expect(screen.getByText('On target')).toBeTruthy();
    expect(screen.queryByText('10 min Warm-up')).toBeNull();
  });

  it('reads a sprint on its peak, in seconds, and never as a miss (Batch 214)', async () => {
    const snapshot = postRideWithIntervalsSnapshot();
    snapshot.data.postWorkoutAnalyses[0].intervals = [
      {
        index: 0,
        label: 'Neuromuscular sprint 1/6',
        role: 'work',
        durationSec: 12,
        pctFtp: 91,
        peakPctFtp: 183.9,
        gradedPctFtp: 183.9,
        maxPowerWatts: 515,
        normalizedPowerWatts: 254,
        targetPctFtpLow: 185,
        targetPctFtpHigh: 185,
        adherence: 'on',
        fade: false,
      },
    ];
    renderPage(snapshot);

    await screen.findByText('Interval execution');
    // A 12-second sprint is not "0 min", and the number shown is the one it was
    // graded on — not the window mean, which would read as a miss against 185%.
    expect(screen.getByText('12 s Neuromuscular sprint 1/6')).toBeTruthy();
    expect(screen.getByText('184% peak · 515 W')).toBeTruthy();
    expect(screen.getByText('On target')).toBeTruthy();
    expect(screen.queryByText('91%')).toBeNull();
  });

  it('says a withheld grade was not measured rather than showing nothing (Batch 214)', async () => {
    const snapshot = postRideWithIntervalsSnapshot();
    snapshot.data.postWorkoutAnalyses[0].intervals = [
      {
        index: 0,
        label: 'Neuromuscular sprint 1/6',
        role: 'work',
        durationSec: 12,
        pctFtp: 54.5,
        gradedPctFtp: 54.5,
        targetPctFtpLow: 185,
        targetPctFtpHigh: 185,
        adherence: null,
        gradeWithheldReason: 'recorded_below_adjacent_recovery',
        fade: false,
      },
    ];
    renderPage(snapshot);

    await screen.findByText('Interval execution');
    expect(screen.getByText('Not measured')).toBeTruthy();
    expect(screen.getByText('the app could not place this window on the effort')).toBeTruthy();
    // The unusable number is not shown at all, and it is never called a miss.
    expect(screen.queryByText('55%')).toBeNull();
    expect(screen.queryByText('Under')).toBeNull();
  });

  it('renders no interval table for a ride without planned structure', async () => {
    renderPage(postRideSnapshot());

    await screen.findByText('After your ride');
    expect(screen.queryByText('Interval execution')).toBeNull();
  });

  it('saves the post-ride check-in from the ride card', async () => {
    const user = userEvent.setup();
    renderPage(postRideSnapshot());

    await screen.findByText('How did it feel?');
    await user.type(screen.getByLabelText('Effort (0–10)'), '8');
    await user.type(screen.getByLabelText('Legs'), '6');
    await user.type(screen.getByLabelText('Feel'), 'hard but fair');
    await user.type(screen.getByLabelText('Notes or a question'), 'Left calf tight.');
    await user.click(screen.getByRole('button', { name: /read my workout/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        '/api/v1/daily-loop/2026-06-20/activities/77777777-7777-4777-8777-777777777777/post-ride-check-in',
        expect.objectContaining({
          method: 'PUT',
          body: JSON.stringify({
            subjectiveScore: 6,
            rpe: 8,
            feel: 'hard but fair',
            notes: 'Left calf tight.',
          }),
        }),
      );
    });
  });

  it('shows a completed ride as a read on its Today row, not the ride controls (Batch 60)', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].status = 'completed';
        snapshot.data.postWorkoutAnalyses = [
          {
            id: '66666666-6666-4666-8666-666666666666',
            activityId: '77777777-7777-4777-8777-777777777777',
            plannedWorkoutId: WORKOUT_ID,
            activityName: 'Tempo ride',
            activityType: 'indoor_cycling',
            generatedAtUtc: '2026-06-20T12:20:00Z',
            promptVersion: 'post-workout-analysis-v2-2026-07-03',
            modelName: 'claude',
            outputMarkdown: '**Recovery protocol:** refuel within 20 minutes.',
            recoveryDecision: { excluded: false, status: 'ready_for_review' },
            timeSeriesSummary: {},
            intervals: [],
            execution: {},
            tomorrowImpact: 'Easy endurance tomorrow.',
            postRideCheckIn: null,
          },
        ];
      }),
    );

    await screen.findByText('Cycle day');
    // The done row shows a Completed state + read affordances, not ride controls.
    expect(screen.getByText('Completed')).toBeTruthy();
    expect(screen.getByText('How did it feel?')).toBeTruthy();
    expect(screen.getByRole('group', { name: 'Outcome' })).toBeTruthy();
    expect(screen.getByText(/Easy endurance tomorrow\./)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /approve & upload/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /^edit$/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /swap day/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /more options/i })).toBeNull();

    // The full coach read sits behind "View analysis" (compact by default).
    expect(screen.queryByText(/refuel within 20 minutes/i)).toBeNull();
    await user.click(screen.getByRole('button', { name: /view analysis/i }));
    expect(await screen.findByText(/refuel within 20 minutes/i)).toBeTruthy();
    // Batch 207: expanding the read no longer mounts a second chat box or
    // fetches that read's own message list — there is one coach, and the
    // launcher anchors to this read while it is open.
    expect(screen.queryByText('Ask about this read')).toBeNull();
    expect(apiFetchMock).not.toHaveBeenCalledWith(
      '/api/v1/briefs/66666666-6666-4666-8666-666666666666/messages',
    );

    // The matched ride folds into the row → no standalone After-your-ride section.
    expect(screen.queryByText('After your ride')).toBeNull();
  });

  it('renders only the latest read when a corrected ride has two analyses (Batch 140)', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].status = 'completed';
        // A re-read after Mark corrected his RPE inserts a *new* analysis row rather
        // than replacing the old one; the payload arrives newest-first. The stale
        // RPE-7 read must not win — the old last-write-wins map surfaced exactly that.
        snapshot.data.postWorkoutAnalyses = [
          {
            id: 'a1a1a1a1-aaaa-4aaa-8aaa-a1a1a1a1a1a1',
            activityId: '77777777-7777-4777-8777-777777777777',
            plannedWorkoutId: WORKOUT_ID,
            activityName: 'Tempo ride',
            activityType: 'indoor_cycling',
            generatedAtUtc: '2026-06-20T12:25:00Z',
            promptVersion: 'post-workout-analysis-v7-2026-07-12',
            modelName: 'claude',
            outputMarkdown: '**Recovery read:** comfortable at the corrected RPE 4.',
            recoveryDecision: { excluded: false, status: 'ready_for_review' },
            timeSeriesSummary: {},
            intervals: [],
            execution: {},
            tomorrowImpact: 'Easy endurance tomorrow.',
            postRideCheckIn: null,
          },
          {
            id: 'b2b2b2b2-bbbb-4bbb-8bbb-b2b2b2b2b2b2',
            activityId: '77777777-7777-4777-8777-777777777777',
            plannedWorkoutId: WORKOUT_ID,
            activityName: 'Tempo ride',
            activityType: 'indoor_cycling',
            generatedAtUtc: '2026-06-20T12:20:00Z',
            promptVersion: 'post-workout-analysis-v7-2026-07-12',
            modelName: 'claude',
            outputMarkdown: '**Recovery read:** graded at the mistaken RPE 7.',
            recoveryDecision: { excluded: false, status: 'ready_for_review' },
            timeSeriesSummary: {},
            intervals: [],
            execution: {},
            tomorrowImpact: 'Easy endurance tomorrow.',
            postRideCheckIn: null,
          },
        ];
      }),
    );

    await screen.findByText('Cycle day');
    // Exactly one read folds into the Today row — not a stale + fresh pair.
    const viewButtons = screen.getAllByRole('button', { name: /view analysis/i });
    expect(viewButtons).toHaveLength(1);
    await user.click(viewButtons[0]);
    // The corrected RPE-4 read shows; the stale RPE-7 read never renders.
    expect(await screen.findByText(/corrected RPE 4/i)).toBeTruthy();
    expect(screen.queryByText(/mistaken RPE 7/i)).toBeNull();
  });

  it('saves the completed-ride log from the Today row to both post-ride endpoints', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts[0].status = 'completed';
        snapshot.data.postWorkoutAnalyses = [
          {
            id: '66666666-6666-4666-8666-666666666666',
            activityId: '77777777-7777-4777-8777-777777777777',
            plannedWorkoutId: WORKOUT_ID,
            activityName: 'Tempo ride',
            activityType: 'indoor_cycling',
            generatedAtUtc: '2026-06-20T12:20:00Z',
            promptVersion: 'post-workout-analysis-v2-2026-07-03',
            modelName: 'claude',
            outputMarkdown: '**Recovery protocol:** refuel within 20 minutes.',
            recoveryDecision: { excluded: false, status: 'ready_for_review' },
            timeSeriesSummary: {},
            intervals: [],
            execution: {},
            tomorrowImpact: 'Easy endurance tomorrow.',
            postRideCheckIn: null,
          },
        ];
      }),
    );

    await screen.findByText('How did it feel?');
    await user.type(screen.getByLabelText('Effort (0–10)'), '7');
    await user.type(screen.getByLabelText('Legs'), '6');
    await user.click(screen.getByRole('button', { name: 'Changed it' }));
    await user.type(screen.getByLabelText('What did you do instead?'), 'Recovery substitution');
    await user.type(screen.getByLabelText('Target / intensity'), 'Capped at 60% FTP');
    await user.type(screen.getByLabelText('What changed?'), 'Accepted the easier recovery ride.');
    await user.click(screen.getByRole('button', { name: /read my workout/i }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        '/api/v1/daily-loop/2026-06-20/activities/77777777-7777-4777-8777-777777777777/post-ride-check-in',
        expect.objectContaining({
          method: 'PUT',
          body: JSON.stringify({
            subjectiveScore: 6,
            rpe: 7,
            feel: null,
            notes: null,
          }),
        }),
      );
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/daily-loop/2026-06-20/planned-workouts/${WORKOUT_ID}/adherence`,
        expect.objectContaining({
          method: 'PUT',
          body: JSON.stringify({
            status: 'modified',
            rpe: 7,
            feel: null,
            notes: null,
            actualWorkoutJson: {
              completedDurationMin: null,
              type: 'Recovery substitution',
              intensity: 'Capped at 60% FTP',
              changeSummary: 'Accepted the easier recovery ride.',
            },
          }),
        }),
      );
    });
  });

  it('a day no plan covers reads "No plan loaded" and links to the builder (Batch 343)', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [];
        snapshot.data.planLoaded = false;
      }),
    );

    expect(await screen.findByText('No plan loaded.')).toBeTruthy();
    expect(screen.queryByText('Rest is the plan today.')).toBeNull();
    await user.click(screen.getByRole('button', { name: /rest day/i }));
    const body = await screen.findByTestId('no-plan-loaded');
    expect(body.textContent).toContain('No plan loaded for today.');
    expect(screen.getByRole('link', { name: 'Make your next plan' }).getAttribute('href')).toBe(
      '/builder',
    );
  });

  it('rest day expands Last night and keeps the day plan collapsed-but-present', async () => {
    const user = userEvent.setup();
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [];
      }),
    );

    // Last night is primary → expanded (comparison table visible in the body).
    expect(await screen.findByText("Last night's sleep")).toBeTruthy();
    expect(screen.getByText(/23 above/)).toBeTruthy();
    // The day plan is present but collapsed: 'Rest day' title + short summary.
    expect(screen.getByText('Rest day')).toBeTruthy();
    expect(screen.getByText('Rest is the plan today.')).toBeTruthy();
    // Its body (empty-state + "I did something else") is hidden until expanded.
    expect(screen.queryByRole('button', { name: /i did something else/i })).toBeNull();

    await user.click(screen.getByRole('button', { name: /rest day/i }));
    expect(await screen.findByText(/Rest is the plan today\. Add something light/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /i did something else/i })).toBeTruthy();
    expect(screen.queryByText('After your ride')).toBeNull();
  });

  it('floats and expands Today for a pending walk check-in on a rest day, once sleep is reviewed (Batch 132)', async () => {
    markSleepReviewed('2026-06-20');
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [];
        snapshot.data.pendingPostWorkoutActivities = [
          {
            activityId: 'cccccccc-1111-4111-8111-cccccccccccc',
            activityName: 'South Lakeland Walking',
            activityType: 'walking',
            activityKind: 'walk',
            plannedWorkoutId: null,
            startUtc: '2026-06-20T07:30:00Z',
            durationMin: 70,
            checkIn: null,
          },
        ];
      }),
    );

    // Today (holding the pending check-in) is the action override's target,
    // so it's already the expanded lead section — no Next strip duplicates it
    // (same "action target === lead ⇒ no strip" rule as Batch 50/123), and its
    // content is visible without an extra click, ahead of Last night on a rest day.
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
    expect(await screen.findByText('South Lakeland Walking')).toBeTruthy();
    expect(screen.getByText('Synced from Garmin · 70 min')).toBeTruthy();
    expect(screen.getByRole('button', { name: /read my workout/i })).toBeTruthy();
  });

  it('floats Today for a generated-but-unseen walk read, and marks it seen once rendered (Batch 132)', async () => {
    markSleepReviewed('2026-06-20');
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [];
        snapshot.data.postWalkAnalyses = [
          {
            id: 'dddddddd-1111-4111-8111-dddddddddddd',
            activityId: 'eeeeeeee-1111-4111-8111-eeeeeeeeeeee',
            activityName: 'South Lakeland Walking',
            activityType: 'walking',
            generatedAtUtc: '2026-06-20T08:40:00Z',
            promptVersion: 'post-walk-v1',
            modelName: 'claude-sonnet-4-6',
            outputMarkdown: '**Walk read:** easy active recovery.',
            heartRateReview: {},
            paceReview: {},
            activeRecoveryContext: {},
            activityCheckIn: null,
          },
        ];
      }),
    );

    // Rendering the read (Today expanded/lead) marks it seen — mirroring
    // markBriefReviewed's mount-time signal.
    await screen.findByText('Walk read');
    await waitFor(() => {
      expect(localStorage.getItem('coach_walk_read_seen_date')).toBe('2026-06-20');
    });
  });

  it('acknowledges a logged activity in the rest-day empty-plan copy instead of the ride-centric line (Batch 132)', async () => {
    markSleepReviewed('2026-06-20');
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [];
        snapshot.data.postWalkAnalyses = [
          {
            id: 'dddddddd-1111-4111-8111-dddddddddddd',
            activityId: 'eeeeeeee-1111-4111-8111-eeeeeeeeeeee',
            activityName: 'South Lakeland Walking',
            activityType: 'walking',
            generatedAtUtc: '2026-06-20T08:40:00Z',
            promptVersion: 'post-walk-v1',
            modelName: 'claude-sonnet-4-6',
            outputMarkdown: '**Walk read:** easy active recovery.',
            heartRateReview: {},
            paceReview: {},
            activeRecoveryContext: {},
            activityCheckIn: null,
          },
        ];
      }),
    );

    // A generated-but-unseen walk read makes Today the lead section (already
    // expanded), so the empty-plan copy is visible without an extra click.
    expect(await screen.findByText("Rest is still the plan today — I've got what you logged below.")).toBeTruthy();
    expect(screen.queryByText(/Just ride it — I'll read it after\./)).toBeNull();
  });

  it('after 20:00 floats the bedroom-prep sections above Last night (order only)', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-06-20T21:30:00'));
    renderPage(); // pre-ride default

    await screen.findByText('Cycle day');
    const tonight = screen.getByText('Tonight');
    const bedroom = screen.getByText('Bedroom');
    const lastNight = screen.getByText("Last night's sleep");
    // Evening: Tonight + Bedroom now sit ahead of Last night in the DOM…
    expect(tonight.compareDocumentPosition(lastNight) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(bedroom.compareDocumentPosition(lastNight) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // …but nothing is added or removed by the clock — every section still exists.
    expect(screen.getByText('Cycle day')).toBeTruthy();
    expect(tonight).toBeTruthy();
    expect(bedroom).toBeTruthy();
    expect(lastNight).toBeTruthy();
  });

  it('shows dormant tonight and bedroom sections during an active holiday', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.holiday = {
          isActive: true,
          awayTonight: true,
          activeWindow: { startDate: '2026-07-12', endDate: '2026-07-16' },
        };
      }),
    );

    await screen.findByText('Cycle day');
    await userEvent.click(screen.getByRole('button', { name: /tonight/i }));
    await userEvent.click(screen.getByRole('button', { name: /bedroom/i }));
    expect(screen.getAllByText('Away on holiday').length).toBeGreaterThan(0);
    expect(
      screen.getAllByText((_, node) => node?.textContent?.includes('Thursday, July 16') ?? false).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByRole('link', { name: /open holiday/i }).length).toBeGreaterThan(0);
    expect(screen.queryByText("Protect tonight's wind-down")).toBeNull();
    expect(screen.queryByRole('link', { name: /tonight's sleep & bedroom/i })).toBeNull();
  });

  it("hides the overnight room glance on Last night's sleep during an active holiday (Batch 121)", async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.holiday = {
          isActive: true,
          awayTonight: false,
          activeWindow: { startDate: '2026-07-12', endDate: '2026-07-16' },
        };
      }),
    );

    await screen.findByText('Cycle day');
    await userEvent.click(screen.getByRole('button', { name: /last night's sleep/i }));
    expect(screen.getByText('Holiday away')).toBeTruthy();
    expect(screen.getByText(/the overnight room read stays dormant/i)).toBeTruthy();
    expect(screen.queryByTestId('overnight-room-verdict-badge')).toBeNull();
  });

  it('reads the hero as recovery, not "good to go", during an active holiday (Batch 121)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.holiday = {
          isActive: true,
          activeWindow: { startDate: '2026-07-12', endDate: '2026-07-16' },
        };
        // Batch 313: the server stores the holiday call with the morning.
        snapshot.data.morningAnalysis!.todaysCall = HOLIDAY_CALL;
      }),
    );

    const hero = await screen.findByRole('region', { name: "Today's call" });
    expect(within(hero).getByText('Holiday')).toBeTruthy();
    expect(
      within(hero).getByText("Good morning, Mark. Enjoy the break. The plan picks up when you're home."),
    ).toBeTruthy();
    expect(hero.getAttribute('data-look')).toBe('recover');
    expect(screen.queryByText(/you're good to go/i)).toBeNull();
  });

  it('leads the morning Next strip with reviewing last night once metrics have synced', async () => {
    // Base is the pre-training phase at 09:00 with a synced morning read and no
    // sleep-reviewed flag → the morning order (sleep → ride; check-in optional)
    // leads with the sleep review, deep-linking to the Sleep hub.
    localStorage.setItem('coach_brief_reviewed_date', '2026-06-20');
    renderPage();
    const strip = await screen.findByRole('region', { name: 'Next action' });
    expect(strip.className).toContain('rounded-2xl');
    expect(strip.className).toContain('border-accent/45');
    expect(within(strip).getByText('Next').className).toContain('text-xs');
    const cta = within(strip).getByRole('link', { name: /review last night's sleep/i });
    expect(cta.getAttribute('href')).toBe('/sleep');
  });

  it('clears the morning Next strip once sleep has been opened — check-in is optional (Batch 60)', async () => {
    // Opening the Sleep hub sets the per-day flag; with the check-in now optional
    // (not a rung), the morning goes all-clear rather than nagging to check in.
    markSleepReviewed('2026-06-20');
    localStorage.setItem('coach_brief_reviewed_date', '2026-06-20');
    renderPage(); // base: not checked in, sleep reviewed, nothing pending → all-clear
    await screen.findByText('Cycle day');
    expect(screen.queryByText(/you're all set/i)).toBeNull();
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
    // The check-in is still offered — the Today card footer keeps its link.
    expect(screen.getByRole('link', { name: /morning check-in/i }).getAttribute('href')).toBe('/check-in');
  });

  it('overrides the phase primary to expand Today for a pending change and flags the collapsed ride card (Batch 50)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        // A ride was analysed today, its check-in still unlogged…
        snapshot.data.postWorkoutAnalyses = [
          {
            id: '66666666-6666-4666-8666-666666666666',
            activityId: '77777777-7777-4777-8777-777777777777',
            activityName: 'Tempo ride',
            activityType: 'indoor_cycling',
            generatedAtUtc: '2026-06-20T12:20:00Z',
            promptVersion: 'post-workout-v1',
            modelName: 'claude-sonnet-4-6',
            outputMarkdown: '**Recovery protocol:** refuel within 20 minutes.',
            recoveryDecision: { excluded: false, status: 'ready_for_review' },
            timeSeriesSummary: { power: { avg: 220 } },
            intervals: [],
            execution: {},
            tomorrowImpact: 'Easy endurance tomorrow.',
            postRideCheckIn: null,
          },
        ];
        // …and the coach also eased today's bike session (the higher-priority action).
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_1',
          changed: true,
          adjustment: { verdict: 'Amber', changed: true },
        };
      }),
    );

    // The Next strip surfaces the top action (the pending change), not the check-in.
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();

    // The action override makes Today lead + expand regardless of phase/clock —
    // even though a ride was analysed (which would otherwise lead After-your-ride).
    await screen.findByText('Cycle day');
    expect(screen.getByRole('button', { name: /approve & upload/i })).toBeTruthy();

    // After-your-ride is collapsed (its check-in form isn't mounted) but its
    // header carries the "needs a tap" warning dot.
    expect(screen.queryByText('How did it feel?')).toBeNull();
    expect(screen.getByLabelText('Needs attention')).toBeTruthy();
  });

  it('suppresses the Next strip when TodayActions already carries the loud next step (Batch 123)', async () => {
    localStorage.setItem('coach_brief_reviewed_date', '2026-06-20');
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.morningAnalysis!.todayActions = [
          {
            kind: 'approve_ride',
            title: "Approve today's eased ride",
            plannedWorkoutId: '11111111-1111-4111-8111-111111111112',
          },
        ];
        snapshot.data.plannedWorkouts[0].id = '11111111-1111-4111-8111-111111111112';
        snapshot.data.plannedWorkouts[0].delivery = {
          liveStatus: 'pushed',
          intervalsEventId: 'evt_1',
          changed: true,
          adjustment: { verdict: 'Amber', changed: true },
        };
      }),
    );

    expect(await screen.findByTestId('today-actions')).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
  });

  it('suppresses the Next strip when it would duplicate the opened Last night section (Batch 123)', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [];
      }),
    );

    expect(await screen.findByText("Last night's sleep")).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
  });

  it('shows an all-clear Next strip when nothing needs a decision (Batch 50)', async () => {
    // Morning all-clear = sleep reviewed AND checked in, with nothing pending.
    markSleepReviewed('2026-06-20');
    localStorage.setItem('coach_brief_reviewed_date', '2026-06-20');
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.manualEntry = {
          id: '12121212-1212-4121-8121-121212121212',
          userId: '11111111-1111-4111-8111-111111111111',
          entryDate: '2026-06-20',
          entryAtUtc: '2026-06-20T07:00:00Z',
          actualWorkoutJson: {},
          supplementsJson: {},
          foodJson: {},
        };
      }),
    );

    await screen.findByText('Cycle day');
    expect(screen.queryByText(/you're all set/i)).toBeNull();
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
  });

  it('suppresses the redundant all-clear strip on a rest day (Batch 115)', async () => {
    // Same all-clear conditions as above, but no workouts today — the Today
    // card already reads "Rest is the plan today.", so the quiet all-set strip
    // underneath it would just repeat that.
    markSleepReviewed('2026-06-20');
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.plannedWorkouts = [];
        snapshot.data.manualEntry = {
          id: '12121212-1212-4121-8121-121212121212',
          userId: '11111111-1111-4111-8111-111111111111',
          entryDate: '2026-06-20',
          entryAtUtc: '2026-06-20T07:00:00Z',
          actualWorkoutJson: {},
          supplementsJson: {},
          foodJson: {},
        };
      }),
    );

    await screen.findByText('Rest day');
    expect(screen.getByText('Rest is the plan today.')).toBeTruthy();
    expect(screen.queryByText(/you're all set/i)).toBeNull();
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
  });

  it('suppresses the redundant all-clear strip during a holiday (Batch 115)', async () => {
    // A holiday day still has (skipped) planned workouts, so dayState.isRest is
    // false — the holiday flag itself is the "nothing to do" signal here.
    markSleepReviewed('2026-06-20');
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.holiday = {
          isActive: true,
          activeWindow: { startDate: '2026-07-12', endDate: '2026-07-16' },
        };
        snapshot.data.manualEntry = {
          id: '12121212-1212-4121-8121-121212121212',
          userId: '11111111-1111-4111-8111-111111111111',
          entryDate: '2026-06-20',
          entryAtUtc: '2026-06-20T07:00:00Z',
          actualWorkoutJson: {},
          supplementsJson: {},
          foodJson: {},
        };
      }),
    );

    await screen.findByText('Cycle day');
    expect(screen.queryByText(/you're all set/i)).toBeNull();
    expect(screen.queryByRole('region', { name: 'Next action' })).toBeNull();
  });

  it('recaps the morning feel inside the verdict hero with the same word vocabulary and a change link', async () => {
    renderPage(
      buildSnapshot((snapshot) => {
        snapshot.data.manualEntry = {
          id: '12121212-1212-4121-8121-121212121212',
          userId: '11111111-1111-4111-8111-111111111111',
          entryDate: '2026-06-20',
          entryAtUtc: '2026-06-20T07:00:00Z',
          subjectiveScore: 6,
          feel: 'a bit more tired',
          actualWorkoutJson: {},
          supplementsJson: {},
          foodJson: {},
        };
      }),
    );

    const hero = await screen.findByRole('region', { name: "Today's call" });
    expect(within(hero).getByText('How you feel today')).toBeTruthy();
    expect(screen.getByText(/You said: OK · a bit more tired/i)).toBeTruthy();
    expect(screen.queryByText(/6\/10/)).toBeNull();
    expect(screen.getByRole('link', { name: 'Change' }).getAttribute('href')).toBe('/check-in');
  });

  it('moves the morning feedback ask into the Last night section instead of stacking it under the verdict (Batch 123)', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByRole('region', { name: "Today's call" });
    expect(screen.queryByText('How does this land?')).toBeNull();

    await user.click(screen.getByRole('button', { name: /last night's sleep/i }));
    expect(screen.getByText('How does this land?')).toBeTruthy();
  });

  it('groups every non-lead section under a quiet "More detail" divider (Batch 54)', async () => {
    renderPage();
    await screen.findByText('Cycle day');

    // The lead/primary section renders before the divider, uncollapsed-styling.
    const divider = screen.getByText('More detail');
    const leadCard = screen.getByRole('button', { name: /cycle day/i }).closest('#home-section-today');
    const lastNightCard = screen
      .getByRole('button', { name: /last night's sleep/i })
      .closest('#home-section-lastNight');

    expect(leadCard!.compareDocumentPosition(divider) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(divider.compareDocumentPosition(lastNightCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(divider.className).toContain('text-xs');
    // The receded section's card is visually quieter (no border/shadow).
    expect(lastNightCard?.className).toContain('border-transparent');
    expect(leadCard?.className).not.toContain('border-transparent');
  });

  it('shows the offline banner while keeping Home visible', async () => {
    onlineStatus = false;
    renderPage();

    expect((await screen.findByRole('status')).textContent ?? '').toMatch(/showing your last saved brief/i);
    expect(screen.getByText('Cycle day')).toBeTruthy(); // the Today section still renders
  });

  // Batch 138: when the persisted / service-worker cache paints an earlier day's
  // brief on a cold open, the user should see a stale-data notice with a real
  // refresh rather than silently reading yesterday.
  it('shows a stale-data notice with a Refresh action when the brief is for an earlier day', async () => {
    vi.setSystemTime(new Date('2026-06-21T09:00:00')); // a day past the snapshot's subjectDate (2026-06-20)
    renderPage();

    const notice = await screen.findByText(/refresh for today/i);
    expect(notice.textContent ?? '').toMatch(/Showing .* brief/i);
    expect(screen.getByRole('button', { name: /^refresh$/i })).toBeTruthy();
    expect(screen.getByText('Cycle day')).toBeTruthy(); // Home still renders behind the notice
  });

  it('shows no stale-data notice when the served brief is already today', async () => {
    // beforeEach freezes today to 2026-06-20, matching the snapshot's subjectDate.
    renderPage();

    expect(await screen.findByText('Cycle day')).toBeTruthy(); // loaded
    expect(screen.queryByText(/refresh for today/i)).toBeNull();
  });

  it('refreshes with a cache-bypassing refetch and clears the notice once today lands', async () => {
    vi.setSystemTime(new Date('2026-06-21T09:00:00'));
    const freshSnapshot: DailyLoopEnvelope = {
      ...baseSnapshot,
      data: { ...baseSnapshot.data, subjectDate: '2026-06-21' },
    };
    apiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path === '/api/v1/daily-loop') {
        // The banner's Refresh forces `cache: 'reload'`; return today's brief only then.
        return Promise.resolve(init?.cache === 'reload' ? freshSnapshot : baseSnapshot);
      }
      if (path.startsWith('/api/v1/bedroom/overnight')) return Promise.resolve(overnightSnapshot);
      return Promise.reject(new Error(`Unexpected request: ${path}`));
    });
    const user = userEvent.setup();

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <DashboardPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await screen.findByText(/refresh for today/i);
    await user.click(screen.getByRole('button', { name: /^refresh$/i }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith('/api/v1/daily-loop', { cache: 'reload' }),
    );
    await waitFor(() => expect(screen.queryByText(/refresh for today/i)).toBeNull());
  });

  it('renders the shared error state when the daily loop fails to load', async () => {
    apiFetchMock.mockClear();
    apiFetchMock.mockImplementation((path: string) =>
      path === '/api/v1/daily-loop'
        ? Promise.reject(new Error('Network down'))
        : Promise.reject(new Error(`Unexpected request: ${path}`)),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <DashboardPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Today's brief couldn't load")).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
  });
  describe('Batch 326 — the Today card says when rides are not reaching Zwift', () => {
    const SENT = {
      liveStatus: 'pushed',
      intervalsEventId: 'evt_1',
      changed: false,
      adjustment: null,
    };
    type Rail = NonNullable<DailyLoopEnvelope['data']['zwiftRail']>;
    const rail = (state: string, extra: Partial<Rail> = {}): Rail => ({
      state,
      pauseDate: null,
      showLoginReminder: false,
      checkedAtUtc: '2026-06-20T06:05:00Z',
      ...extra,
    });
    const READY = 'Already in Zwift, ready to ride.';
    const PAUSED =
      'Not reaching Zwift: intervals.icu has paused your account. Log in at intervals.icu once, then restart Zwift.';

    it('says the ride is in Zwift while the account reaches it', async () => {
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.plannedWorkouts[0].delivery = SENT;
          snapshot.data.zwiftRail = rail('ok');
        }),
      );

      expect(await screen.findByText(READY)).toBeTruthy();
    });

    it('keeps the words a day from an older server always had', async () => {
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.plannedWorkouts[0].delivery = SENT;
        }),
      );

      expect(await screen.findByText(READY)).toBeTruthy();
    });

    it('says why, and the fix, when intervals.icu has paused the account', async () => {
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.plannedWorkouts[0].delivery = SENT;
          snapshot.data.zwiftRail = rail('paused');
        }),
      );

      expect(await screen.findByText(PAUSED)).toBeTruthy();
      expect(screen.queryByText(READY)).toBeNull();
    });

    it('says the pause on a ride not yet sent too', async () => {
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.zwiftRail = rail('paused');
        }),
      );

      expect(await screen.findByText(PAUSED)).toBeTruthy();
      expect(screen.queryByText('Not yet in Zwift.')).toBeNull();
    });

    it('says a lost link and its fix', async () => {
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.plannedWorkouts[0].delivery = SENT;
          snapshot.data.zwiftRail = rail('unlinked');
        }),
      );

      expect(
        await screen.findByText(
          "Not reaching Zwift: intervals.icu has lost its link to Zwift. Reconnect Zwift in intervals.icu's settings.",
        ),
      ).toBeTruthy();
    });

    it('claims nothing past intervals.icu when it cannot check', async () => {
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.plannedWorkouts[0].delivery = SENT;
          snapshot.data.zwiftRail = rail('unknown');
        }),
      );

      expect(
        await screen.findByText("Sent to intervals.icu. The app can't check that it reached Zwift."),
      ).toBeTruthy();
      expect(screen.queryByText(READY)).toBeNull();
    });

    it('reminds him to log in during the last week before a pause', async () => {
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.plannedWorkouts[0].delivery = SENT;
          snapshot.data.zwiftRail = rail('login_due', {
            pauseDate: '2027-01-05',
            showLoginReminder: true,
          });
        }),
      );

      expect(await screen.findByText(READY)).toBeTruthy();
      expect(
        screen.getByText(
          'Log in at intervals.icu before Tue 5 Jan to keep your rides reaching Zwift.',
        ),
      ).toBeTruthy();
    });

    it('does not say a skip removes it from Zwift while it is not there', async () => {
      const user = userEvent.setup();
      renderPage(
        buildSnapshot((snapshot) => {
          snapshot.data.plannedWorkouts[0].delivery = SENT;
          snapshot.data.zwiftRail = rail('paused');
        }),
      );

      // Batch 54: Skip lives behind the "More options" overflow menu.
      await user.click(await screen.findByRole('button', { name: /more options/i }));
      await user.click(await screen.findByRole('menuitem', { name: /^skip$/i }));

      expect(await screen.findByText(/It will be marked as skipped\./)).toBeTruthy();
      expect(screen.queryByText(/It will be removed from Zwift\./)).toBeNull();
    });
  });
});


describe('Batch 372 — one immediate pick and an honest completed day', () => {
  it('shows the tired pick before Read it without the duplicate approval controls', async () => {
    renderPage(buildSnapshot((snapshot) => {
      const workout = snapshot.data.plannedWorkouts[0];
      workout.delivery = { liveStatus: 'pushed', intervalsEventId: 'synthetic', changed: true, adjustment: {} };
      snapshot.data.morningAnalysis!.todayActions = [{
        kind: 'pick_ride', title: 'Choose your ride', plannedWorkoutId: workout.id,
        choices: [{ variant: 'zone2', label: 'Easy Zone 2' }, { variant: 'tempo', label: 'Tempo' }],
      }];
    }));
    expect(await screen.findByLabelText('Your morning brief is ready — read it')).toBeTruthy();
    expect(await screen.findByRole('button', { name: 'Easy Zone 2' })).toBeTruthy();
    expect(screen.getByTestId('pick-ride').compareDocumentPosition(screen.getByLabelText('Your morning brief is ready — read it')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Tempo' })).toBeTruthy();
    expect(screen.getByText('No pick: the planned ride stays on Zwift.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^Approve & upload$/i })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Ignore' })).toBeNull();
  });

  it('replaces the morning instruction once the planned ride is complete', async () => {
    renderPage(buildSnapshot((snapshot) => {
      snapshot.data.plannedWorkouts[0].status = 'completed';
    }));
    const hero = await screen.findByTestId('todays-call');
    expect(within(hero).getByText('Done')).toBeTruthy();
    expect(within(hero).getByText(/Tempo ride logged/)).toBeTruthy();
    expect(within(hero).queryByText(/Make it count/)).toBeNull();
  });

  it('does not call the day done when another ride is unfinished', async () => {
    renderPage(buildSnapshot((snapshot) => {
      snapshot.data.plannedWorkouts[0].status = 'completed';
      snapshot.data.plannedWorkouts.push({ ...snapshot.data.plannedWorkouts[0], id: '99999999-9999-4999-8999-999999999999', status: 'planned' });
    }));
    const hero = await screen.findByTestId('todays-call');
    expect(within(hero).queryByText('Done')).toBeNull();
  });

  it('says no plan even when an unplanned activity is logged', async () => {
    const user = userEvent.setup();
    renderPage(buildSnapshot((snapshot) => {
      snapshot.data.planLoaded = false;
      snapshot.data.plannedWorkouts = [];
      snapshot.data.pendingPostWorkoutActivities = [{
        activityId: '99999999-9999-4999-8999-999999999999', activityName: 'Circuit',
        activityType: 'strength_training', activityKind: 'strength', startUtc: '2026-06-20T07:00:00Z', durationMin: 20,
      }];
    }));
    await screen.findByText('Rest day');
    if (!screen.queryByTestId('no-plan-loaded')) await user.click(screen.getByRole('button', { name: /Rest day/i }));
    expect(await screen.findByTestId('no-plan-loaded')).toBeTruthy();
    expect(screen.queryByText(/Rest is still the plan today/)).toBeNull();
  });
});

// Batch 415 (docs/drafts/2026-12-28-batch-415-wording.md): when the app would rather he moved
// a session, Home says so first, with the buttons for it, before he has opened the brief.
describe('Batch 415 — a move on offer', () => {
  const SWAP_CALL = {
    state: 23,
    key: 'swap_recommended',
    headline: 'Swap recommended',
    line: "Your body's still recovering. Swap today's hard session with Saturday's easy ride and you keep both this week. If you'd rather not, make today rest or an easy spin.",
    reading: 'still_recovering',
    readingWords: 'Still recovering',
    look: 'recover',
  };
  const REST_CALL = {
    state: 14,
    key: 'rest_day',
    headline: 'Rest day',
    line: "Well timed — your body's still recovering, and rest is exactly what it needs.",
    reading: 'still_recovering',
    readingWords: 'Still recovering',
    look: 'recover',
    weekMove: "One for the week: swap tomorrow's hard session with Saturday's easy ride.",
  };
  const move = (title: string, targetDate: string) => ({
    kind: 'apply_swap' as const,
    title,
    detail: 'Pull Easy Zone 2 forward.',
    plannedWorkoutId: WORKOUT_ID,
    targetDate,
  });
  const unreadCta = () => screen.getByLabelText('Your morning brief is ready — read it');

  it('leads with the move and both choices while the brief is unread', async () => {
    renderPage(buildSnapshot((snapshot) => {
      const workout = snapshot.data.plannedWorkouts[0];
      workout.delivery = { liveStatus: 'pushed', intervalsEventId: 'synthetic', changed: true, adjustment: {} };
      snapshot.data.morningAnalysis!.todaysCall = SWAP_CALL;
      snapshot.data.morningAnalysis!.todayActions = [
        move('Move Tempo ride from Tuesday to Saturday', '2026-06-27'),
        { kind: 'approve_ride', title: "Approve today's eased ride", plannedWorkoutId: workout.id },
        { kind: 'sleep', title: 'Add a wind-down breathwork session tonight', href: '/sleep' },
      ];
    }));

    const hero = await screen.findByTestId('todays-call');
    expect(within(hero).getByText('Swap recommended')).toBeTruthy();
    expect(within(hero).getByText(`Good morning, Mark. ${SWAP_CALL.line}`)).toBeTruthy();
    expect(within(hero).queryByTestId('call-week-move')).toBeNull();

    // The move first, then the easier ride, in one "Choose one" card above "Read it".
    const card = screen.getByTestId('choose-one');
    expect(within(card).getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Apply',
      'Approve',
    ]);
    // The solid button is the one the call recommends.
    expect(
      within(card).getAllByRole('button').map((button) => button.className.includes('text-on-primary')),
    ).toEqual([true, false]);
    expect(card.compareDocumentPosition(unreadCta()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The other nudges wait for the brief, as before.
    expect(screen.queryByText('Add a wind-down breathwork session tonight')).toBeNull();
    expect(screen.getAllByTestId('today-actions')).toHaveLength(1);
  });

  it("keeps a rest day's headline, adds the week's move, and shows its button", async () => {
    const user = userEvent.setup();
    renderPage(buildSnapshot((snapshot) => {
      snapshot.data.plannedWorkouts = [];
      snapshot.data.morningAnalysis!.todaysCall = REST_CALL;
      snapshot.data.morningAnalysis!.todayActions = [
        move('Move VO2 5x4 from Wednesday to Saturday', '2026-06-27'),
      ];
    }));

    const hero = await screen.findByTestId('todays-call');
    expect(within(hero).getByText('Rest day')).toBeTruthy();
    expect(within(hero).getByTestId('call-week-move').textContent).toBe(
      `${REST_CALL.weekMove} The button's below.`,
    );
    expect(unreadCta()).toBeTruthy();
    await user.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/${WORKOUT_ID}/swap`,
        expect.objectContaining({ method: 'POST', body: JSON.stringify({ targetDate: '2026-06-27' }) }),
      ),
    );
  });

  it('an eased ride with no move still waits for the brief', async () => {
    renderPage(buildSnapshot((snapshot) => {
      const workout = snapshot.data.plannedWorkouts[0];
      workout.delivery = { liveStatus: 'pushed', intervalsEventId: 'synthetic', changed: true, adjustment: {} };
      snapshot.data.morningAnalysis!.todayActions = [
        { kind: 'approve_ride', title: "Approve today's eased ride", plannedWorkoutId: workout.id },
      ];
    }));

    expect(await screen.findByLabelText('Your morning brief is ready — read it')).toBeTruthy();
    expect(screen.queryByTestId('today-actions')).toBeNull();
  });
});

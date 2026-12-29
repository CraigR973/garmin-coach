import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { ReviewsPage } from './ReviewsPage';

const apiFetchMock = vi.fn();

vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

function envelope(period: 'weekly' | 'monthly', withReview: boolean) {
  return {
    data: {
      period,
      periodStart: '2026-06-22',
      periodEnd: '2026-06-28',
      dayCount: 7,
      rollup: {
        coverage: {
          expectedDays: 7,
          sleepNights: 7,
          sleepMissingDays: 0,
          recoveryDays: 7,
          recoveryMissingDays: 0,
          morningVerdictDays: 7,
          morningVerdictMissingDays: 0,
          thermalNights: 7,
          thermalMissingDays: 0,
          activityCount: 4,
          plannedCount: 5,
          adherenceCapturedCount: 3,
          coverageStatus: 'good',
        },
        sleep: {
          nights: 7,
          avgScore: 72.5,
          avgAgeAdjustedScore: 76.5,
          avgDurationMin: 450,
          avgDeepMin: 60,
          avgRemMin: 80,
          trend: 'increasing',
          trendEvidence: {
            metricKey: 'sleep_score',
            firstHalfMean: 70,
            secondHalfMean: 75,
            delta: 5,
            firstHalfCount: 3,
            secondHalfCount: 4,
            minAbsoluteDelta: 0,
            trend: 'increasing',
          },
        },
        recovery: {
          days: 7,
          avgHrvMs: 52.1,
          avgReadiness: 63.4,
          avgRestingHrBpm: 48,
          avgBodyBatteryCharged: 70,
          trend: 'stable',
          trendEvidence: {
            metricKey: 'readiness_score',
            firstHalfMean: 64,
            secondHalfMean: 63,
            delta: -1,
            firstHalfCount: 3,
            secondHalfCount: 4,
            minAbsoluteDelta: 4,
            trend: 'stable',
          },
        },
        trainingLoad: {
          activityCount: 4,
          totalLoad: 320,
          totalDurationMin: 260,
          byType: { cycling: 300, strength_training: 20 },
        },
        adherence: {
          plannedCount: 5,
          capturedCount: 3,
          statusCounts: { completed: 3 },
          sourceState: 'planned_workouts_present',
          zeroInterpretation: null,
        },
        verdicts: { green: 4, amber: 2, red: 1, total: 7 },
        thermal: {
          nights: 7,
          avgIndoorPeakC: 19.2,
          avgOutdoorOvernightLowC: 9.1,
          disruptionNights: 1,
          indoorPeakSource: {
            sleepWindowNights: 7,
            clockFallbackNights: 0,
            meaning: 'Indoor peaks are measured over the hours Mark was recorded asleep.',
          },
        },
      },
      strength: {
        trend: 'stable',
        trendReason: 'Frequency holding at ~1.5/wk over 28 days.',
        sessions4w: 6,
        sessionsPerWeek4w: 1.5,
        loadedSessions4w: 5,
        circuitSessions4w: 1,
        sessions12w: 18,
        sourceState: 'tracked_strength_activity_present',
        zeroInterpretation: null,
      },
      insights: {
        ftpDriftStatus: 'rising',
        earlyWarningStatus: 'watch',
        earlyWarningFired: false,
      },
      review: withReview
        ? {
            analysisId: '11111111-1111-4111-8111-111111111111',
            generatedAtUtc: '2026-06-28T18:00:00Z',
            modelName: 'claude-sonnet-4-6',
            promptVersion: 'reviews-v1',
            markdown: '**Trends**\n- Sleep improving across the week.',
          }
        : null,
    },
    meta: { generatedAtUtc: '2026-06-28T18:00:00Z' },
    errors: [],
  };
}

describe('ReviewsPage', () => {
  it('renders the deterministic rollup and generates a narrative', async () => {
    apiFetchMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'POST' && path === '/api/v1/reviews/weekly/run') {
        return Promise.resolve(envelope('weekly', true));
      }
      if (path === '/api/v1/reviews/weekly') {
        return Promise.resolve(envelope('weekly', false));
      }
      return Promise.reject(new Error(`Unexpected request: ${path}`));
    });

    const queryClient = new QueryClient();
    const user = userEvent.setup();

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ReviewsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    // Deterministic rollup summary is shown first, with no narrative yet.
    expect(await screen.findByText('Sleep')).toBeTruthy();
    expect(screen.getByText('Recovery')).toBeTruthy();
    expect(screen.getByText(/No review has been generated/)).toBeTruthy();

    await user.click(screen.getByRole('button', { name: 'Generate review' }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        '/api/v1/reviews/weekly/run',
        expect.objectContaining({ method: 'POST' }),
      );
    });

    expect(await screen.findByText(/Sleep improving across the week/)).toBeTruthy();
  });

  // Batch 313: the week's mornings in the call's words (signed off by Craig on Mark's
  // behalf, 4 Oct 2026), never a colour count.
  it('counts the mornings as recovered, some fatigue and still recovering', async () => {
    apiFetchMock.mockImplementation((path: string) => {
      if (path === '/api/v1/reviews/weekly') {
        return Promise.resolve(envelope('weekly', false));
      }
      return Promise.reject(new Error(`Unexpected request: ${path}`));
    });

    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ReviewsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Mornings')).toBeTruthy();
    expect(
      screen.getByText('4 recovered · 2 some fatigue · 1 still recovering'),
    ).toBeTruthy();
    expect(screen.queryByText('Verdicts')).toBeNull();
    expect(screen.queryByText(/\b\d+G · \d+A · \d+R\b/)).toBeNull();
  });

  // Batch 415: his circuits were added to his dumbbells in one count.
  it('counts his dumbbells and his circuits apart, with no figure for the two together', async () => {
    apiFetchMock.mockImplementation((path: string) =>
      path === '/api/v1/reviews/weekly'
        ? Promise.resolve(envelope('weekly', false))
        : Promise.reject(new Error(`Unexpected request: ${path}`)),
    );
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ReviewsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect((await screen.findByText('Dumbbells (4w)')).nextSibling?.textContent).toBe('5 · 1.25 a week');
    expect(screen.getByText('Circuits (4w)').nextSibling?.textContent).toBe('1 · 0.25 a week');
    expect(screen.queryByText('Sessions (4w)')).toBeNull();
    expect(screen.queryByText(/Frequency holding/)).toBeNull();
  });

  it('explains the bedroom figures under the written review (Batch 273.2)', async () => {
    const withWorking = envelope('weekly', true);
    (withWorking.data.rollup.thermal as Record<string, unknown>).provenance = [
      {
        figure: 'review.thermal.disruptionNights',
        label: 'nights the bedroom was warm enough to disrupt sleep',
        value: 1,
        units: 'nights',
        rule: 'a night counts when its peak reaches the threshold',
        window: { kind: 'sleep', startUtc: '2026-06-22', endUtc: '2026-06-28', label: null },
        sources: { nightsInPeriod: 7, nightsWithAPeak: 7, nightsFromSleepWindow: 7, nightsFromClockFallback: 0 },
        threshold: { name: 'thermal disruption', comparedAgainst: 20, units: '°C', source: null },
      },
    ];
    apiFetchMock.mockImplementation((path: string) =>
      path === '/api/v1/reviews/weekly'
        ? Promise.resolve(withWorking)
        : Promise.reject(new Error(`Unexpected request: ${path}`)),
    );

    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ReviewsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const panel = await screen.findByTestId('provenance-panel');
    expect(within(panel).getByText('Nights warm enough to disrupt sleep — 1')).toBeTruthy();
    expect(within(panel).getByText(/7 of the 7 in this period/)).toBeTruthy();
    expect(screen.getByText(/Sleep improving across the week/).compareDocumentPosition(panel)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it('lists the days Mark disagreed with, where he reads the week (Batch 274)', async () => {
    const withDissent = envelope('weekly', true);
    (withDissent.data as Record<string, unknown>).dissents = [
      {
        id: '66666666-6666-4666-8666-666666666666',
        kind: 'verdict',
        analysisId: '22222222-2222-4222-8222-222222222222',
        subjectDate: '2026-06-24',
        figure: null,
        label: null,
        verdict: 'Red',
        reason: 'HRV was a point under a floor Garmin had moved.',
        createdAtUtc: '2026-06-24T08:00:00Z',
      },
    ];
    apiFetchMock.mockImplementation((path: string) =>
      path === '/api/v1/reviews/weekly'
        ? Promise.resolve(withDissent)
        : Promise.reject(new Error(`Unexpected request: ${path}`)),
    );

    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ReviewsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const list = await screen.findByLabelText('Days you disagreed with');
    expect(within(list).getByText(/HRV was a point under a floor Garmin had moved/)).toBeTruthy();
    expect(within(list).getByText(/Red/)).toBeTruthy();
  });

  it('switches to the monthly period', async () => {
    apiFetchMock.mockImplementation((path: string) => {
      if (path === '/api/v1/reviews/weekly') return Promise.resolve(envelope('weekly', false));
      if (path === '/api/v1/reviews/monthly') return Promise.resolve(envelope('monthly', false));
      return Promise.reject(new Error(`Unexpected request: ${path}`));
    });

    const queryClient = new QueryClient();
    const user = userEvent.setup();

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ReviewsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await screen.findByText('Sleep');
    await user.click(screen.getByRole('tab', { name: 'Monthly' }));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith('/api/v1/reviews/monthly');
    });
  });
});

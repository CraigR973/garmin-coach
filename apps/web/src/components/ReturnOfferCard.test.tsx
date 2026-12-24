import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ReturnOfferCard, type ReturnOffer } from './ReturnOfferCard';
import { TodaysCallHero } from './TodaysCallHero';

const apiFetchMock = vi.fn();

vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

// Invented: a break after the week of 9 Mar.
const OFFER: ReturnOffer = {
  lastHardWeekStart: '2026-03-09',
  title: 'Pick up where you left off',
  body:
    "Your last hard week was the week of 9 Mar. I'd repeat that week's hard sessions next, then " +
    'carry on from the weeks you missed. Your easy rides, strength and the end of your plan stay ' +
    'as they are.',
  showLabel: 'Show me',
  notNowLabel: 'Not now',
  previewHeading: 'Your hard sessions from here',
  applyLabel: 'Use this plan',
  doneLine: 'Done. Your hard sessions now pick up from the week of 9 Mar.',
  fingerprint: 'a>b|c>kept',
  changes: [
    {
      plannedWorkoutId: 'a',
      workoutDate: '2026-04-06',
      kept: false,
      line: 'Tue 6 Apr: VO₂ (30/15s, 4 × 10 @ 116%) → VO₂ (30/30s, 3 × 10 @ 118%) (as on 10 Mar)',
    },
    { plannedWorkoutId: 'c', workoutDate: '2026-04-08', kept: true, line: 'Thu 8 Apr: kept as you set it' },
  ],
};

function renderCard() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ReturnOfferCard />
    </QueryClientProvider>,
  );
}

// Batch 408: after a break, Home offers to pick up from his last hard week.
describe('return offer card', () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
  });

  it('shows the offer, and the preview only when he asks', async () => {
    apiFetchMock.mockResolvedValueOnce({ data: OFFER });
    renderCard();
    expect(await screen.findByText('Pick up where you left off')).toBeTruthy();
    expect(screen.getByText(OFFER.body)).toBeTruthy();
    expect(screen.queryByText('Your hard sessions from here')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Show me' }));
    expect(screen.getByText('Your hard sessions from here')).toBeTruthy();
    expect(screen.getByText(OFFER.changes[0].line)).toBeTruthy();
    expect(screen.getByText('Thu 8 Apr: kept as you set it')).toBeTruthy();
    expect(apiFetchMock).toHaveBeenCalledTimes(1);
  });

  it('applies exactly what he saw and says it is done', async () => {
    apiFetchMock
      .mockResolvedValueOnce({ data: OFFER })
      .mockResolvedValueOnce({ data: { doneLine: OFFER.doneLine, changed: 1, deliveries: 1 } })
      .mockResolvedValue({ data: null });
    renderCard();
    await userEvent.click(await screen.findByRole('button', { name: 'Show me' }));
    await userEvent.click(screen.getByRole('button', { name: 'Use this plan' }));

    expect(await screen.findByText(OFFER.doneLine)).toBeTruthy();
    const [path, options] = apiFetchMock.mock.calls[1] as [string, RequestInit];
    expect(path).toBe('/api/v1/restructure/return-offer/apply');
    expect(JSON.parse(String(options.body))).toEqual({ fingerprint: 'a>b|c>kept' });
  });

  it('puts it aside for this break with Not now', async () => {
    apiFetchMock.mockResolvedValueOnce({ data: OFFER }).mockResolvedValue({ data: null });
    renderCard();
    await userEvent.click(await screen.findByRole('button', { name: 'Not now' }));

    await waitFor(() => expect(screen.queryByText('Pick up where you left off')).toBeNull());
    const [path, options] = apiFetchMock.mock.calls[1] as [string, RequestInit];
    expect(path).toBe('/api/v1/restructure/return-offer/dismiss');
    expect(JSON.parse(String(options.body))).toEqual({ lastHardWeekStart: '2026-03-09' });
  });

  it('shows nothing when there is no offer', async () => {
    apiFetchMock.mockResolvedValueOnce({ data: null });
    const { container } = renderCard();
    await waitFor(() => expect(apiFetchMock).toHaveBeenCalled());
    expect(container.textContent).toBe('');
  });
});

describe("today's call: the repeat line", () => {
  it('shows each repeat line after the first-days-back line', () => {
    const line =
      "Today's VO₂ repeats your last one (10 Mar) instead of stepping up: you've missed two hard weeks.";
    render(
      <TodaysCallHero call={null} reason="Reason." back="Day 1 of 3 back." repeats={[line]} />,
    );
    const shown = screen.getAllByTestId(/call-(return|repeat)/).map((node) => node.textContent);
    expect(shown).toEqual(['Day 1 of 3 back.', line]);
  });
});

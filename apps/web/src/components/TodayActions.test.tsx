import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { toast } from 'sonner';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { DailyLoopData } from '@/hooks/useDailyLoop';
import { TodayActions } from './TodayActions';
import { RIDE_PICK_DEFAULT } from '@/lib/homeCheckInWords';

type TodayAction = NonNullable<DailyLoopData['morningAnalysis']>['todayActions'][number];
type TodayWorkout = DailyLoopData['plannedWorkouts'][number];

const apiFetchMock = vi.fn();

vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

function ride(overrides: Partial<TodayWorkout> = {}): TodayWorkout {
  return {
    id: 'w1',
    workoutType: 'bike_sweet_spot',
    delivery: { changed: true },
    ...overrides,
  } as unknown as TodayWorkout;
}

function renderActions(
  actions: TodayAction[],
  workouts: TodayWorkout[] = [],
  zwiftRail?: DailyLoopData['zwiftRail'],
  recommendsMove?: boolean,
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  // Batch 326: the day the app already holds, which says whether rides reach Zwift.
  if (zwiftRail !== undefined) client.setQueryData(['daily-loop', 'today'], { data: { zwiftRail } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TodayActions actions={actions} workouts={workouts} recommendsMove={recommendsMove} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  apiFetchMock.mockReset();
});

describe('TodayActions — one choice for one session (Batch 335)', () => {
  const move: TodayAction = {
    kind: 'apply_swap',
    title: 'Move Sweet Spot to Saturday',
    plannedWorkoutId: 'w1',
    targetDate: '2026-10-10',
  };
  const ease: TodayAction = {
    kind: 'approve_ride',
    title: 'Substitute recovery',
    detail: 'No intervals, ~60% FTP for 29 min.',
    plannedWorkoutId: 'w1',
  };

  it('puts the move and the easier ride for one session in one "Choose one" card', () => {
    renderActions([move, ease, { kind: 'sleep', title: 'Wind-down breathwork tonight' }], [ride()]);

    const card = screen.getByTestId('choose-one');
    expect(card.textContent).toContain('Choose one');
    expect(card.textContent).toContain(
      'Move it or ride the easier version today, not both. Taking one takes the other away.',
    );
    expect(card.querySelectorAll('button')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Apply' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeTruthy();
    expect(screen.getByText('Wind-down breathwork tonight')).toBeTruthy();
  });

  // Batch 415: one of the two buttons is solid green. "Swap recommended" over a solid
  // "Approve" would recommend one thing and point at the other.
  it("gives the solid button to the move when the day's call recommends it", () => {
    const solid = (name: string) =>
      screen.getByRole('button', { name }).className.includes('text-on-primary');

    const { unmount } = renderActions([move, ease], [ride()], undefined, true);
    expect([solid('Apply'), solid('Approve')]).toEqual([true, false]);
    unmount();

    // A call that keeps its own headline (a head cold, say) keeps its own choice first.
    const plain = renderActions([move, ease], [ride()]);
    expect([solid('Apply'), solid('Approve')]).toEqual([false, true]);
    plain.unmount();

    const pick: TodayAction = {
      kind: 'pick_ride',
      title: 'Choose your ride',
      plannedWorkoutId: 'w1',
      choices: [
        { variant: 'zone2', label: 'Easy Zone 2' },
        { variant: 'tempo', label: 'Tempo' },
      ],
    };
    renderActions([move, pick], [ride()], undefined, true);
    expect([solid('Apply'), solid('Easy Zone 2'), solid('Tempo')]).toEqual([true, false, false]);
  });

  it('keeps only the move once the easier ride is approved', () => {
    renderActions([move, ease], [ride({ delivery: { changed: false } as TodayWorkout['delivery'] })]);

    expect(screen.queryByTestId('choose-one')).toBeNull();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });

  // Batch 415: today's list holds only today's sessions, so asking for the session in it
  // dropped every move for a later day. The server withdraws a move that can no longer be
  // taken (`open_move_offer`), so what it sends is shown.
  it("offers a later day's move, whose session is not in today's list", () => {
    renderActions([{ ...move, title: 'Move VO2 from Wednesday to Saturday' }], []);

    expect(screen.getByText('Move VO2 from Wednesday to Saturday')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeTruthy();
  });

  it.each(['completed', 'skipped'])('drops the move of a session already %s today', (status) => {
    renderActions([move], [ride({ status } as Partial<TodayWorkout>)]);

    expect(screen.queryByTestId('today-actions')).toBeNull();
  });

  it('drops the easier ride of a session that is no longer today', () => {
    renderActions([ease], [ride({ id: 'w2' })]);

    expect(screen.queryByTestId('today-actions')).toBeNull();
  });
});

describe('TodayActions (Batch 86)', () => {
  it('renders swap, ride, sleep, and thermal actions with the right affordances', () => {
    const actions: TodayAction[] = [
      {
        kind: 'apply_swap',
        title: 'Move VO2 5x4 to Saturday',
        detail: 'Pull Zone 2 forward to today.',
        plannedWorkoutId: 'h1',
        targetDate: '2026-07-18',
      },
      {
        kind: 'approve_ride',
        title: "Approve today's eased ride",
        detail: 'Cut 20-30%, drop a zone, no HIT/VO2.',
        plannedWorkoutId: 'w1',
      },
      { kind: 'sleep', title: 'Wind-down breathwork tonight', href: '/sleep' },
      { kind: 'thermal', title: 'Pre-cool the bedroom tonight', href: '/sleep' },
    ];

    renderActions(actions, [ride(), ride({ id: 'h1', delivery: { changed: false } as TodayWorkout['delivery'] })]);

    expect(screen.getByTestId('today-actions')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeTruthy();
    expect(screen.getByText('Wind-down breathwork tonight')).toBeTruthy();
    expect(screen.getByText('Pre-cool the bedroom tonight')).toBeTruthy();
    // Informational nudges deep-link to their hub.
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.getAttribute('href'))).toEqual(['/sleep', '/sleep']);
  });

  it('approves the eased ride through the existing rail', async () => {
    apiFetchMock.mockResolvedValue({});
    const actions: TodayAction[] = [
      { kind: 'approve_ride', title: "Approve today's eased ride", plannedWorkoutId: 'w1' },
    ];

    renderActions(actions, [ride()]);
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        '/api/v1/workout-delivery/planned-workouts/w1/approve-adjustment',
        { method: 'POST' },
      ),
    );
  });

  it('says the adjustment went to intervals.icu while rides are not reaching Zwift', async () => {
    vi.mocked(toast.success).mockClear();
    apiFetchMock.mockResolvedValue({});
    const actions: TodayAction[] = [
      { kind: 'approve_ride', title: "Approve today's eased ride", plannedWorkoutId: 'w1' },
    ];
    const paused = {
      state: 'paused',
      pauseDate: null,
      showLoginReminder: false,
      checkedAtUtc: '2026-10-07T17:05:00Z',
    };

    renderActions(actions, [ride()], paused);
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));

    await waitFor(() =>
      expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Coach's adjustment sent to intervals.icu"),
    );
    expect(vi.mocked(toast.success)).not.toHaveBeenCalledWith("Coach's adjustment uploaded to Zwift");
  });

  it('applies a swap through the existing swap endpoint', async () => {
    apiFetchMock.mockResolvedValue({});
    const actions: TodayAction[] = [
      {
        kind: 'apply_swap',
        title: 'Move VO2 to Saturday',
        plannedWorkoutId: 'h1',
        targetDate: '2026-07-18',
      },
    ];

    renderActions(actions, [ride({ id: 'h1' })]);
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith('/api/v1/workout-delivery/planned-workouts/h1/swap', {
        method: 'POST',
        body: JSON.stringify({ targetDate: '2026-07-18' }),
      }),
    );
  });

  it('drops an eased-ride action once the ride is no longer pending', () => {
    const actions: TodayAction[] = [
      { kind: 'approve_ride', title: "Approve today's eased ride", plannedWorkoutId: 'w1' },
    ];

    // delivery.changed=false → already approved/pushed, so no stale "Approve".
    renderActions(actions, [ride({ delivery: { changed: false } } as Partial<TodayWorkout>)]);

    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    // The only action dropped out, so the whole block is absent.
    expect(screen.queryByTestId('today-actions')).toBeNull();
  });

  it('renders nothing when there are no actions', () => {
    renderActions([], []);
    expect(screen.queryByTestId('today-actions')).toBeNull();
  });
});

describe('TodayActions: a tired morning lets Mark pick (Batch 306)', () => {
  const pick: TodayAction = {
    kind: 'pick_ride',
    title: 'How do you want to ride VO₂ today?',
    detail: 'Same length either way. If you pick neither, the planned session stays on Zwift.',
    plannedWorkoutId: 'w1',
    choices: [
      { variant: 'zone2', label: 'Easy Zone 2' },
      { variant: 'tempo', label: 'Tempo' },
    ],
  };

  it('offers both versions with the signed-off words', () => {
    renderActions([pick], [ride({ workoutType: 'bike_vo2' } as Partial<TodayWorkout>)]);

    expect(screen.getByTestId('pick-ride')).toBeTruthy();
    expect(screen.getByText('Same length either way.')).toBeTruthy();
    expect(screen.getByText('How do you want to ride VO₂ today?')).toBeTruthy();
    expect(
      screen.getByText(RIDE_PICK_DEFAULT),
    ).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Easy Zone 2' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Tempo' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });

  it.each([
    ['Easy Zone 2', 'zone2'],
    ['Tempo', 'tempo'],
  ])('uploads the version he picks: %s', async (label, variant) => {
    apiFetchMock.mockResolvedValue({});
    renderActions([pick], [ride({ workoutType: 'bike_vo2' } as Partial<TodayWorkout>)]);

    await userEvent.click(screen.getByRole('button', { name: label }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/api/v1/workout-delivery/planned-workouts/w1/approve-adjustment?variant=${variant}`,
        { method: 'POST' },
      ),
    );
  });

  it('leaves the list once he has picked', () => {
    renderActions(
      [pick],
      [ride({ workoutType: 'bike_vo2', delivery: { changed: false } } as Partial<TodayWorkout>)],
    );

    expect(screen.queryByTestId('pick-ride')).toBeNull();
    expect(screen.queryByTestId('today-actions')).toBeNull();
  });
});

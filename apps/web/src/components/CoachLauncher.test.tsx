import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { afterEach, describe, expect, it, vi, beforeEach } from 'vitest';
import { CoachLauncher } from './CoachLauncher';
import { ORIGIN_PROMPTS, openCoach, originForPath } from '@/lib/coachOrigin';
import {
  CoachAnchorProvider,
  useCoachAnchor,
  useRegisterCoachAnchor,
} from '@/contexts/CoachAnchorContext';

const apiFetchMock = vi.fn();

vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

function renderLauncher(route = '/', timeZone = 'Europe/London') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        <CoachLauncher userId="00000000-0000-4000-8000-000000000185" timeZone={timeZone} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('originForPath', () => {
  it('maps each surface to its origin, defaulting to general', () => {
    expect(originForPath('/')).toBe('home');
    expect(originForPath('/sleep')).toBe('sleep');
    expect(originForPath('/brief')).toBe('morning_brief');
    expect(originForPath('/delivery')).toBe('week');
    expect(originForPath('/settings')).toBe('general');
    // Batch 324: the plan builder, where his proposed next plan waits.
    expect(originForPath('/builder')).toBe('next_plan');
    expect(ORIGIN_PROMPTS.next_plan).toBe('Ask about your next plan');
  });
});

describe('CoachLauncher', () => {
  beforeEach(() => {
    localStorage.clear();
    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue({ data: [] });
  });

  it('is reachable from a page with no analysis row of its own', async () => {
    const user = userEvent.setup();
    renderLauncher('/sleep');

    // Batch 179.1: Sleep borrows the morning read and has no `Analysis` of its
    // own, so before this there was nothing here to hang a conversation on.
    await user.click(screen.getByLabelText('Ask about your sleep'));

    expect(await screen.findByLabelText('Ask your coach a question')).toBeTruthy();
  });

  it('sends the origin with the question and never a read id', async () => {
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({ data: [] });
    renderLauncher('/sleep');

    await user.click(screen.getByLabelText('Ask about your sleep'));
    const textarea = await screen.findByLabelText('Ask your coach a question');
    await user.type(textarea, 'Why was my deep sleep short?');
    await user.click(screen.getByRole('button', { name: /^ask$/i }));

    await waitFor(() => {
      const post = apiFetchMock.mock.calls.find((call) => call[1]?.method === 'POST');
      expect(post).toBeTruthy();
      expect(post?.[0]).toBe('/api/v1/coach/messages');
      expect(JSON.parse(post?.[1].body as string)).toEqual({
        question: 'Why was my deep sleep short?',
        originKind: 'sleep',
      });
    });
  });

  it('shows an unread marker for a coach-initiated weekly review until opened', async () => {
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({
      data: [
        {
          id: '00000000-0000-4000-8000-000000000001',
          analysisId: '00000000-0000-4000-8000-000000000002',
          originKind: 'weekly_review',
          originDate: '2026-08-02',
          role: 'assistant',
          content: '**Bottom line:** Recovery held steady while load rose.',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-08-02T17:00:00Z',
        },
      ],
    });

    renderLauncher('/');

    const unreadLauncher = await screen.findByLabelText(/new coach message/i);
    await user.click(unreadLauncher);

    expect(await screen.findByText(/Recovery held steady while load rose/)).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByLabelText('Ask about today')).toBeTruthy();
    });
    expect(
      localStorage.getItem(
        'coach:last-seen-assistant:v1:00000000-0000-4000-8000-000000000185',
      ),
    ).toBe('00000000-0000-4000-8000-000000000001');
  });

  it('opens from the weekly push deep-link and anchors the reply to the review', async () => {
    const user = userEvent.setup();
    const reviewMessage = {
      id: '00000000-0000-4000-8000-000000000011',
      analysisId: '00000000-0000-4000-8000-000000000012',
      originKind: 'weekly_review',
      originDate: '2026-08-02',
      role: 'assistant',
      content: '**Bottom line:** Sleep consistency was the week\'s biggest win.',
      proposedPlannedWorkoutId: null,
      createdAtUtc: '2026-08-02T17:00:00Z',
    };
    apiFetchMock.mockResolvedValue({ data: [reviewMessage] });

    renderLauncher('/?coach=open');

    const textarea = await screen.findByLabelText('Ask your coach a question');
    await user.type(textarea, 'What should I protect next week?');
    await user.click(screen.getByRole('button', { name: /^ask$/i }));

    await waitFor(() => {
      const post = apiFetchMock.mock.calls.find((call) => call[1]?.method === 'POST');
      expect(JSON.parse(post?.[1].body as string)).toEqual({
        question: 'What should I protect next week?',
        analysisId: '00000000-0000-4000-8000-000000000012',
        originKind: 'weekly_review',
      });
    });
  });

  it('shows the honest error state when a 200 arrives in the wrong shape', async () => {
    // Batch 253 (UX241-06). This fetch was the one in the app with no schema
    // guard: a 200 whose `data` is not an array made `messages.length` undefined,
    // took the falsy branch, and rendered the *empty* state. After an API change
    // Mark's 268-message history read as deleted, with an invitation to start
    // over and no way to distinguish that from data loss. Batch 193.2 built an
    // honest error state for *failed* fetches; it could not fire here because
    // nothing threw.
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({ data: { messages: [] } });

    renderLauncher('/trends');
    await user.click(screen.getByLabelText('Ask about your trends'));

    expect(
      await screen.findByText(/Could not load your conversation/i),
    ).toBeTruthy();
    expect(screen.queryByText(/Nothing here yet/i)).toBeNull();
  });

  it('still shows the empty state for a genuinely empty thread', async () => {
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({ data: [] });

    renderLauncher('/trends');
    await user.click(screen.getByLabelText('Ask about your trends'));

    expect(await screen.findByText(/Nothing here yet/i)).toBeTruthy();
  });

  it('shows the rolling thread in order with profile-local day separators and times', async () => {
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({
      data: [
        {
          id: '00000000-0000-4000-8000-0000000000a1',
          analysisId: '00000000-0000-4000-8000-0000000000b1',
          originKind: 'morning_brief',
          originDate: null,
          role: 'user',
          content: 'Why is today Amber?',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-07-31T22:50:00Z',
        },
        {
          id: '00000000-0000-4000-8000-0000000000a2',
          analysisId: null,
          originKind: 'sleep',
          originDate: '2026-07-30',
          role: 'assistant',
          content: 'Your HRV dropped overnight.',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-07-31T22:55:00Z',
        },
        {
          id: '00000000-0000-4000-8000-0000000000a3',
          analysisId: null,
          originKind: 'trends',
          originDate: '2026-08-01',
          role: 'user',
          content: 'How has that changed this month?',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-07-31T23:10:00Z',
        },
      ],
    });

    renderLauncher('/trends');
    await user.click(screen.getByLabelText('Ask about your trends'));

    // The conversation survives the read it started on (179.4).
    expect(await screen.findByText('Why is today Amber?')).toBeTruthy();
    expect(await screen.findByText('Your HRV dropped overnight.')).toBeTruthy();
    expect(screen.getByText('How has that changed this month?')).toBeTruthy();

    // Europe/London is one hour ahead of UTC in July. The final message crosses
    // local midnight even though all three UTC timestamps are still 31 July.
    expect(screen.getAllByRole('separator')).toHaveLength(2);
    expect(screen.getByRole('separator', { name: 'Friday, 31 July 2026' })).toBeTruthy();
    expect(screen.getByRole('separator', { name: 'Saturday, 1 August 2026' })).toBeTruthy();
    expect(screen.getByLabelText('Sent Friday, 31 July 2026 at 23:50')).toBeTruthy();
    expect(screen.getByLabelText('Sent Friday, 31 July 2026 at 23:55')).toBeTruthy();
    expect(screen.getByLabelText('Sent Saturday, 1 August 2026 at 00:10')).toBeTruthy();

    const conversation = screen.getByRole('list', { name: 'Coach conversation' });
    expect(within(conversation).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Why is today Amber?23:50',
      'Your HRV dropped overnight.23:55',
      'How has that changed this month?00:10',
    ]);
  });

  it('stays out of the way on the pre-auth routes', () => {
    renderLauncher('/access');
    expect(screen.queryByLabelText(/ask/i)).toBeNull();
  });

  it('shows an unread marker for a coach-initiated state-change turn, not only a weekly review', async () => {
    // UX192-04 / CR189-01: the predicate used to hard-code `weekly_review`, so
    // Batch 187's state-change coach could write a turn that lit nothing.
    apiFetchMock.mockResolvedValue({
      data: [
        {
          id: '00000000-0000-4000-8000-000000000021',
          analysisId: null,
          originKind: 'state_change',
          originDate: '2026-08-06',
          role: 'assistant',
          content: 'Your chronic deload escalation has cleared.',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-08-06T07:00:00Z',
        },
      ],
    });

    renderLauncher('/');

    expect(await screen.findByLabelText(/new coach message/i)).toBeTruthy();
  });

  it('presents loading, error-with-retry, and empty states distinctly', async () => {
    apiFetchMock.mockRejectedValue(new Error('network down'));
    renderLauncher('/');

    const user = userEvent.setup();
    await user.click(screen.getByLabelText('Ask about today'));

    expect(
      await screen.findByText(/could not load your conversation/i),
    ).toBeTruthy();
    const retryButton = screen.getByRole('button', { name: /try again/i });

    apiFetchMock.mockResolvedValue({ data: [] });
    await user.click(retryButton);

    expect(await screen.findByText(/nothing here yet/i)).toBeTruthy();
  });

  it('shows the question immediately and a thinking indicator while the reply is pending', async () => {
    const user = userEvent.setup();
    let resolvePost: (value: unknown) => void = () => {};
    apiFetchMock.mockImplementation((_path: string, options?: { method?: string }) => {
      if (options?.method === 'POST') {
        return new Promise((resolve) => {
          resolvePost = resolve;
        });
      }
      return Promise.resolve({ data: [] });
    });

    renderLauncher('/');
    await user.click(screen.getByLabelText('Ask about today'));

    const textarea = await screen.findByLabelText('Ask your coach a question');
    await user.type(textarea, 'How is my week looking?');
    await user.click(screen.getByRole('button', { name: /^ask$/i }));

    expect(await screen.findByText('How is my week looking?')).toBeTruthy();
    expect(screen.getByLabelText('Your coach is thinking')).toBeTruthy();

    resolvePost({
      data: {
        userMessage: {
          id: '00000000-0000-4000-8000-0000000000d1',
          analysisId: null,
          originKind: 'home',
          role: 'user',
          content: 'How is my week looking?',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-08-06T07:00:00Z',
        },
        assistantMessage: {
          id: '00000000-0000-4000-8000-0000000000d2',
          analysisId: null,
          originKind: 'home',
          role: 'assistant',
          content: 'On track.',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-08-06T07:00:05Z',
        },
      },
    });

    await waitFor(() => {
      expect(screen.queryByLabelText('Your coach is thinking')).toBeNull();
    });
  });

  it('scrolls the thread pane to the newest turn on open, not scrollTop 0', async () => {
    // UX192-02: jsdom does no real layout, so `scrollHeight` is stubbed on the
    // prototype before mount — the assertion is that the effect actively sets
    // `scrollTop` to whatever the pane reports, not that jsdom computed a
    // real 28,380px pane.
    const scrollHeightSpy = vi
      .spyOn(Element.prototype, 'scrollHeight', 'get')
      .mockReturnValue(28_380);
    apiFetchMock.mockResolvedValue({
      data: [
        {
          id: '00000000-0000-4000-8000-0000000000a1',
          analysisId: null,
          originKind: 'home',
          role: 'assistant',
          content: 'Old turn',
          proposedPlannedWorkoutId: null,
          createdAtUtc: '2026-07-01T07:00:00Z',
        },
      ],
    });
    const user = userEvent.setup();
    renderLauncher('/');
    await user.click(screen.getByLabelText('Ask about today'));

    const pane = await screen.findByRole('list', { name: 'Coach conversation' });
    await waitFor(() => {
      expect(pane.scrollTop).toBe(28_380);
    });

    scrollHeightSpy.mockRestore();
  });
});

// --- Batch 207: one coach everywhere ----------------------------------------

function renderAnchoredLauncher(analysisId: string | null, route = '/brief') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

  function Screen() {
    useRegisterCoachAnchor(analysisId);
    return <CoachLauncher userId="00000000-0000-4000-8000-000000000185" timeZone="Europe/London" />;
  }

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        <CoachAnchorProvider>
          <Screen />
        </CoachAnchorProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('CoachLauncher anchoring (Batch 207 / UX192-07)', () => {
  beforeEach(() => {
    localStorage.clear();
    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue({ data: [] });
  });

  it('attaches the read the screen is showing to a question asked from the launcher', async () => {
    // The defect this closes: a launcher question asked while standing on the
    // brief used to be stored with analysis_id = NULL, so it could never appear
    // against the read it was obviously about.
    const user = userEvent.setup();
    renderAnchoredLauncher('11111111-1111-4111-8111-111111111111');

    await user.click(screen.getByRole('button', { name: /ask about this morning's brief/i }));
    await user.type(screen.getByLabelText(/ask your coach a question/i), 'why so easy?');
    await user.click(screen.getByRole('button', { name: /ask/i }));

    await waitFor(() => {
      const post = apiFetchMock.mock.calls.find(
        ([url, init]) => url === '/api/v1/coach/messages' && init?.method === 'POST',
      );
      expect(post).toBeTruthy();
      expect(JSON.parse(post![1].body)).toMatchObject({
        question: 'why so easy?',
        analysisId: '11111111-1111-4111-8111-111111111111',
        originKind: 'morning_brief',
      });
    });
  });

  it('sends no anchor from a screen that is not showing a read', async () => {
    const user = userEvent.setup();
    renderAnchoredLauncher(null, '/settings');

    await user.click(screen.getByRole('button', { name: /ask your coach anything/i }));
    await user.type(screen.getByLabelText(/ask your coach a question/i), 'how do I export?');
    await user.click(screen.getByRole('button', { name: /ask/i }));

    await waitFor(() => {
      const post = apiFetchMock.mock.calls.find(
        ([url, init]) => url === '/api/v1/coach/messages' && init?.method === 'POST',
      );
      expect(post).toBeTruthy();
      const body = JSON.parse(post![1].body);
      expect(body.analysisId).toBeUndefined();
      expect(body.originKind).toBe('general');
    });
  });
});

describe('useRegisterCoachAnchor', () => {
  it('only clears the anchor if it still owns it', () => {
    // A sheet closing over a page must not wipe the anchor the page underneath
    // has already re-registered.
    const seen: Array<string | null> = [];

    function Probe() {
      seen.push(useCoachAnchor());
      return null;
    }
    function Page() {
      useRegisterCoachAnchor('page-read');
      return null;
    }
    function Sheet() {
      useRegisterCoachAnchor('sheet-read');
      return null;
    }

    const { rerender } = render(
      <CoachAnchorProvider>
        <Page />
        <Sheet />
        <Probe />
      </CoachAnchorProvider>,
    );
    expect(seen.at(-1)).toBe('sheet-read');

    // Close the sheet; the page's anchor must survive rather than going null.
    rerender(
      <CoachAnchorProvider>
        <Page />
        <Probe />
      </CoachAnchorProvider>,
    );
    expect(seen.at(-1)).toBe('page-read');
  });
});

// --- Batch 255: the weekly-review latch --------------------------------------

const REVIEW_ID = '00000000-0000-4000-8000-000000000012';

function threadMessage(overrides: Record<string, unknown>) {
  return {
    id: '00000000-0000-4000-8000-000000000001',
    analysisId: null,
    originKind: 'weekly_review',
    originDate: '2026-08-02',
    role: 'assistant',
    content: 'a turn',
    proposedPlannedWorkoutId: null,
    createdAtUtc: '2026-08-02T17:00:00Z',
    ...overrides,
  };
}

/** A pushed review Mark has already replied to once. */
function answeredReviewThread() {
  return [
    threadMessage({
      id: '00000000-0000-4000-8000-000000000021',
      analysisId: REVIEW_ID,
      content: '**Bottom line:** Sleep consistency was the biggest win.',
    }),
    threadMessage({
      id: '00000000-0000-4000-8000-000000000022',
      role: 'user',
      analysisId: REVIEW_ID,
      content: 'What should I protect next week?',
      createdAtUtc: '2026-08-02T17:05:00Z',
    }),
    threadMessage({
      id: '00000000-0000-4000-8000-000000000023',
      analysisId: REVIEW_ID,
      content: 'Protect the Saturday ride.',
      createdAtUtc: '2026-08-02T17:05:00Z',
    }),
  ];
}

async function ask(user: ReturnType<typeof userEvent.setup>, question: string) {
  await user.type(await screen.findByLabelText(/ask your coach a question/i), question);
  await user.click(screen.getByRole('button', { name: /^ask$/i }));
  let body: Record<string, unknown> | undefined;
  await waitFor(() => {
    const post = apiFetchMock.mock.calls.find(
      ([url, init]) => url === '/api/v1/coach/messages' && init?.method === 'POST',
    );
    expect(post).toBeTruthy();
    body = JSON.parse(post![1].body as string);
  });
  return body!;
}

describe('CoachLauncher — the weekly-review latch (Batch 255)', () => {
  beforeEach(() => {
    localStorage.clear();
    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue({ data: [] });
  });

  it('releases the pushed review once Mark has answered it', async () => {
    // The production failure this closes. The old test asked "is the newest
    // assistant message a weekly review?", which is true forever after the
    // first reply — because the reply is *stored* as a weekly_review turn too.
    // In production that pinned 39 of 39 messages across twelve days to a
    // six-day-stale review, including questions about that same morning.
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({ data: answeredReviewThread() });
    renderLauncher('/sleep?coach=open');

    expect(await ask(user, 'Why was my REM so high?')).toEqual({
      question: 'Why was my REM so high?',
      originKind: 'sleep',
    });
  });

  it('lets the screen the question was asked from win once the push is answered', async () => {
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({ data: answeredReviewThread() });
    renderAnchoredLauncher('11111111-1111-4111-8111-111111111111', '/brief?coach=open');

    expect(await ask(user, 'Why is this morning amber?')).toEqual({
      question: 'Why is this morning amber?',
      analysisId: '11111111-1111-4111-8111-111111111111',
      originKind: 'morning_brief',
    });
  });

  it('still seeds the first question after a push, and only the first', async () => {
    // Both halves in one thread, because the defect was never the precedence —
    // it was that the precedence never expired.
    const user = userEvent.setup();
    const push = threadMessage({
      id: '00000000-0000-4000-8000-000000000031',
      analysisId: REVIEW_ID,
      content: '**Bottom line:** Recovery held while load rose.',
    });

    apiFetchMock.mockResolvedValue({ data: [push] });
    const first = renderAnchoredLauncher('11111111-1111-4111-8111-111111111111', '/?coach=open');
    expect(await ask(user, 'What should I protect?')).toMatchObject({
      analysisId: REVIEW_ID,
      originKind: 'weekly_review',
    });
    first.unmount();

    apiFetchMock.mockReset();
    apiFetchMock.mockResolvedValue({
      data: [
        push,
        threadMessage({
          id: '00000000-0000-4000-8000-000000000032',
          role: 'user',
          analysisId: REVIEW_ID,
          content: 'What should I protect?',
          createdAtUtc: '2026-08-02T17:05:00Z',
        }),
        threadMessage({
          id: '00000000-0000-4000-8000-000000000033',
          analysisId: REVIEW_ID,
          content: 'The Saturday ride.',
          createdAtUtc: '2026-08-02T17:05:00Z',
        }),
      ],
    });
    renderAnchoredLauncher('11111111-1111-4111-8111-111111111111', '/?coach=open');
    expect(await ask(user, 'And my REM last night?')).toMatchObject({
      analysisId: '11111111-1111-4111-8111-111111111111',
      originKind: 'home',
    });
  });

  it('opens from the plan builder\u2019s own button and asks about the next plan', async () => {
    const user = userEvent.setup();
    apiFetchMock.mockResolvedValue({ data: [] });
    renderLauncher('/builder');

    act(() => openCoach());

    const textarea = await screen.findByLabelText('Ask your coach a question');
    expect(screen.getAllByText('Ask about your next plan').length).toBeGreaterThan(0);
    await user.type(textarea, 'Is Saturday too much?');
    await user.click(screen.getByRole('button', { name: /^ask$/i }));

    await waitFor(() => {
      const post = apiFetchMock.mock.calls.find((call) => call[1]?.method === 'POST');
      expect(JSON.parse(post?.[1].body as string)).toEqual({
        question: 'Is Saturday too much?',
        originKind: 'next_plan',
      });
    });
  });
});

// --- Batch 397: a question whose answer did not come back ---------------------

describe('CoachLauncher — a question whose answer did not come back (Batch 397)', () => {
  const QUESTION = "Is Saturday's ride still the long one?";
  const ANSWER = 'Yes, two hours and easy.';
  const EARLIER = [
    threadMessage({
      id: '00000000-0000-4000-8000-000000000041',
      role: 'user',
      originKind: 'home',
      content: 'How is my week looking?',
    }),
    threadMessage({
      id: '00000000-0000-4000-8000-000000000042',
      originKind: 'home',
      content: 'On track.',
    }),
  ];
  const TURN = [
    threadMessage({
      id: '00000000-0000-4000-8000-000000000043',
      role: 'user',
      originKind: 'home',
      content: QUESTION,
      createdAtUtc: '2026-08-06T07:00:00Z',
    }),
    threadMessage({
      id: '00000000-0000-4000-8000-000000000044',
      originKind: 'home',
      content: ANSWER,
      createdAtUtc: '2026-08-06T07:00:00Z',
    }),
  ];
  /** What the phone gets when its request is cut: by Vercel after 120 seconds, or by the network. */
  const CUT = new TypeError('Failed to fetch');

  /** The coach's side: what is stored, what is being answered, and each question as it arrives. */
  function fakeCoach() {
    const coach = {
      stored: [...EARLIER],
      answering: null as string | null,
      /** Set to make the conversation itself unreachable. */
      unreachable: false,
      /** Set to hold the conversation back until it is called. */
      holdThread: false,
      releaseThread: () => {},
      posts: [] as string[],
      reads: 0,
      answer: (_body: unknown) => {},
      cut: (_error: unknown) => {},
    };
    apiFetchMock.mockImplementation(
      async (_path: string, options?: { method?: string; body?: string }) => {
        if (options?.method === 'POST') {
          coach.posts.push(JSON.parse(options.body ?? '{}').question);
          return new Promise((resolve, reject) => {
            coach.answer = resolve;
            coach.cut = reject;
          });
        }
        coach.reads += 1;
        if (coach.unreachable) throw CUT;
        if (coach.holdThread) {
          await new Promise<void>((resolve) => {
            coach.releaseThread = resolve;
          });
        }
        return {
          data: [...coach.stored],
          meta: { hasMore: false, answering: coach.answering },
        };
      },
    );
    return coach;
  }

  const box = () => screen.getByLabelText<HTMLTextAreaElement>('Ask your coach a question');
  const thinking = () => screen.queryByLabelText('Your coach is thinking');
  const pane = () => screen.getByRole('list', { name: 'Coach conversation' });

  function setup(route = '/') {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[route]}>
          <CoachLauncher
            userId="00000000-0000-4000-8000-000000000185"
            timeZone="Europe/London"
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    return { user, queryClient, ...view };
  }

  async function open(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByLabelText('Ask about today'));
    await screen.findByText('On track.');
  }

  async function send(user: ReturnType<typeof userEvent.setup>, question = QUESTION) {
    await user.type(box(), question);
    await user.click(screen.getByRole('button', { name: /^ask$/i }));
    await waitFor(() => expect(thinking()).toBeTruthy());
  }

  beforeEach(() => {
    localStorage.clear();
    apiFetchMock.mockReset();
    vi.mocked(toast.error).mockReset();
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('shows the stored answer when the request was cut as it was stored (26 Nov 2026)', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    coach.stored.push(...TURN);
    await act(async () => coach.cut(CUT));

    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(within(pane()).getAllByText(QUESTION)).toHaveLength(1);
    await waitFor(() => expect(thinking()).toBeNull());
    expect(box().value).toBe('');
    expect(toast.error).not.toHaveBeenCalled();
    expect(coach.posts).toEqual([QUESTION]);
  });

  it('says nothing about a question until it has read the thread', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    coach.stored.push(...TURN);
    coach.holdThread = true;
    await act(async () => coach.cut(CUT));
    await act(async () => void (await vi.advanceTimersByTimeAsync(2_000)));

    expect(thinking()).toBeTruthy();
    expect(box().disabled).toBe(true);
    expect(toast.error).not.toHaveBeenCalled();

    await act(async () => coach.releaseThread());
    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(box().value).toBe('');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('keeps looking for an answer that is still being written when the request is cut', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    coach.answering = QUESTION;
    const readsBefore = coach.reads;
    await act(async () => coach.cut(CUT));
    await waitFor(() => expect(coach.reads).toBeGreaterThan(readsBefore));

    // As far as he can see nothing has happened: his question, and the coach thinking.
    expect(within(pane()).getByText(QUESTION)).toBeTruthy();
    expect(thinking()).toBeTruthy();
    expect(box().disabled).toBe(true);
    expect(box().value).toBe('');
    expect(toast.error).not.toHaveBeenCalled();

    coach.stored.push(...TURN);
    coach.answering = null;
    await act(async () => void (await vi.advanceTimersByTimeAsync(5_000)));

    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(within(pane()).getAllByText(QUESTION)).toHaveLength(1);
    expect(thinking()).toBeNull();
    expect(box().disabled).toBe(false);
    expect(box().value).toBe('');
    expect(toast.error).not.toHaveBeenCalled();
    expect(coach.posts).toEqual([QUESTION]);

    // And it stops looking once there is nothing to look for.
    const readsWhenAnswered = coach.reads;
    await act(async () => void (await vi.advanceTimersByTimeAsync(30_000)));
    expect(coach.reads).toBe(readsWhenAnswered);
  });

  it('keeps a question that was not stored in the box, says so once, and can send it again', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    await act(async () => coach.cut(CUT));

    await waitFor(() => expect(box().value).toBe(QUESTION));
    expect(thinking()).toBeNull();
    expect(box().disabled).toBe(false);
    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith(
      "We couldn't confirm that change. Refresh before trying again.",
    );

    await user.click(screen.getByRole('button', { name: /^ask$/i }));
    await waitFor(() => expect(coach.posts).toEqual([QUESTION, QUESTION]));
    coach.stored.push(...TURN);
    await act(async () => coach.answer({ data: {} }));
    expect(await screen.findByText(ANSWER)).toBeTruthy();
    await waitFor(() => expect(box().value).toBe(''));
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('gives the question back when the answer it was waiting for fails', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);
    coach.answering = QUESTION;
    await act(async () => coach.cut(CUT));
    await waitFor(() => expect(thinking()).toBeTruthy());
    expect(toast.error).not.toHaveBeenCalled();

    coach.answering = null;
    await act(async () => void (await vi.advanceTimersByTimeAsync(5_000)));

    await waitFor(() => expect(box().value).toBe(QUESTION));
    expect(thinking()).toBeNull();
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('shows a question that is being answered after the page was reloaded, and then its answer', async () => {
    // 24 Nov 2026: the second send came while the first was still being answered, from a page
    // that no longer knew it had asked. A fresh page knows nothing but what the coach tells it.
    const coach = fakeCoach();
    coach.answering = QUESTION;
    const { user } = setup();
    await open(user);

    expect(within(pane()).getByText(QUESTION)).toBeTruthy();
    expect(thinking()).toBeTruthy();
    expect(box().disabled).toBe(true);

    coach.stored.push(...TURN);
    coach.answering = null;
    await act(async () => void (await vi.advanceTimersByTimeAsync(5_000)));

    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(thinking()).toBeNull();
    expect(box().disabled).toBe(false);
    expect(coach.posts).toEqual([]);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it.each([
    ['fails', (coach: ReturnType<typeof fakeCoach>) => coach.cut(CUT)],
    ['comes back', (coach: ReturnType<typeof fakeCoach>) => coach.answer({ data: {} })],
  ])('shows an answer the thread brings before its own request %s', async (_how, end) => {
    // A request can hang on a dead connection long after the answer was stored, and the thread
    // is read again whenever the app comes back into view.
    const coach = fakeCoach();
    const { user, queryClient } = setup();
    await open(user);
    await send(user);

    coach.stored.push(...TURN);
    await act(async () => void (await queryClient.refetchQueries({ queryKey: ['coach-thread'] })));

    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(within(pane()).getAllByText(QUESTION)).toHaveLength(1);
    expect(thinking()).toBeNull();
    expect(box().disabled).toBe(false);
    expect(box().value).toBe('');

    // He can go on to the next question, and the old request ending does not touch it.
    await user.type(box(), 'And Sunday?');
    await act(async () => end(coach));
    expect(box().value).toBe('And Sunday?');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('never shows an answered question as still waiting', async () => {
    // The turn is stored an instant before the coach stops saying it is being answered.
    const coach = fakeCoach();
    coach.stored.push(...TURN);
    coach.answering = QUESTION;
    const { user } = setup();
    await open(user);

    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(within(pane()).getAllByText(QUESTION)).toHaveLength(1);
    expect(thinking()).toBeNull();
  });

  it('holds the question and the dots until the answer is on screen', async () => {
    // The POST comes back first and the thread is fetched again after it. In between, the
    // question used to vanish, with no answer yet and the box open to ask it again.
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    coach.stored.push(...TURN);
    coach.holdThread = true;
    const readsBefore = coach.reads;
    await act(async () => coach.answer({ data: {} }));
    await waitFor(() => expect(coach.reads).toBeGreaterThan(readsBefore));
    await act(async () => void (await vi.advanceTimersByTimeAsync(1_000)));

    expect(within(pane()).getByText(QUESTION)).toBeTruthy();
    expect(thinking()).toBeTruthy();
    expect(box().disabled).toBe(true);

    await act(async () => coach.releaseThread());
    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(thinking()).toBeNull();
    expect(box().disabled).toBe(false);
    expect(box().value).toBe('');
  });

  it('empties the box when the answer arrived but the thread could not be fetched', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    coach.unreachable = true;
    await act(async () => coach.answer({ data: {} }));

    expect(await screen.findByText(/could not load your conversation/i)).toBeTruthy();
    expect(box().value).toBe('');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('empties the box when a question it gave back turns out to have been stored', async () => {
    const coach = fakeCoach();
    const { user, queryClient } = setup();
    await open(user);
    await send(user);

    // Nothing reaches the coach for a while, so it cannot say what became of the question.
    coach.unreachable = true;
    await act(async () => coach.cut(CUT));
    await waitFor(() => expect(box().value).toBe(QUESTION));
    expect(toast.error).toHaveBeenCalledTimes(1);

    coach.unreachable = false;
    coach.stored.push(...TURN);
    await act(async () => void (await queryClient.refetchQueries({ queryKey: ['coach-thread'] })));

    expect(await screen.findByText(ANSWER)).toBeTruthy();
    await waitFor(() => expect(box().value).toBe(''));
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('never empties the box of words he has changed since', async () => {
    const coach = fakeCoach();
    const { user, queryClient } = setup();
    await open(user);
    await send(user);
    coach.unreachable = true;
    await act(async () => coach.cut(CUT));
    await waitFor(() => expect(box().value).toBe(QUESTION));

    await user.type(box(), ' And Sunday?');
    coach.unreachable = false;
    coach.stored.push(...TURN);
    await act(async () => void (await queryClient.refetchQueries({ queryKey: ['coach-thread'] })));

    expect(await screen.findByText(ANSWER)).toBeTruthy();
    expect(box().value).toBe(`${QUESTION} And Sunday?`);
  });

  it('does not take the same words asked another day for the question it lost', async () => {
    const coach = fakeCoach();
    coach.stored.push(...TURN);
    const { user } = setup();
    await open(user);
    await send(user);

    await act(async () => coach.cut(CUT));

    await waitFor(() => expect(box().value).toBe(QUESTION));
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('does not take a question asked elsewhere since for the one it lost', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    coach.stored.push(
      threadMessage({
        id: '00000000-0000-4000-8000-000000000045',
        role: 'user',
        originKind: 'home',
        content: 'Asked on the other phone?',
      }),
      threadMessage({
        id: '00000000-0000-4000-8000-000000000046',
        originKind: 'home',
        content: 'Answered there.',
      }),
    );
    await act(async () => coach.cut(CUT));

    expect(await screen.findByText('Answered there.')).toBeTruthy();
    expect(box().value).toBe(QUESTION);
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('does not guess when it had not loaded the conversation before he asked', async () => {
    const coach = fakeCoach();
    coach.unreachable = true;
    const { user } = setup();
    await user.click(screen.getByLabelText('Ask about today'));
    await screen.findByText(/could not load your conversation/i);
    await user.type(box(), QUESTION);
    await user.click(screen.getByRole('button', { name: /^ask$/i }));
    await waitFor(() => expect(coach.posts).toEqual([QUESTION]));

    // The same words are there, but whether they are today's it cannot know.
    coach.unreachable = false;
    coach.stored.push(...TURN);
    await act(async () => coach.cut(CUT));

    await waitFor(() => expect(box().value).toBe(QUESTION));
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('still shows the question and the dots after the sheet is closed and opened again', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);

    await user.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByLabelText('Ask your coach a question')).toBeNull());
    await open(user);

    expect(within(pane()).getByText(QUESTION)).toBeTruthy();
    expect(thinking()).toBeTruthy();
    expect(box().disabled).toBe(true);

    coach.stored.push(...TURN);
    await act(async () => coach.answer({ data: {} }));
    expect(await screen.findByText(ANSWER)).toBeTruthy();
  });

  it('keeps a question given back while the sheet was closed', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await send(user);
    await user.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByLabelText('Ask your coach a question')).toBeNull());

    await act(async () => coach.cut(CUT));
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    await open(user);

    expect(box().value).toBe(QUESTION);
    expect(thinking()).toBeNull();
  });

  it('keeps what he typed when the sheet is closed and opened again', async () => {
    fakeCoach();
    const { user } = setup();
    await open(user);
    await user.type(box(), 'Half a ques');

    await user.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByLabelText('Ask your coach a question')).toBeNull());
    await open(user);

    expect(box().value).toBe('Half a ques');
  });

  it('sends nothing for a blank box, or while a question is being answered', async () => {
    const coach = fakeCoach();
    const { user } = setup();
    await open(user);
    await user.type(box(), '   ');
    fireEvent.submit(box().closest('form') as HTMLFormElement);
    await act(async () => void (await vi.advanceTimersByTimeAsync(100)));
    expect(coach.posts).toEqual([]);
    expect(thinking()).toBeNull();
    expect(toast.error).not.toHaveBeenCalled();

    await user.clear(box());
    await send(user);
    fireEvent.submit(box().closest('form') as HTMLFormElement);
    await act(async () => void (await vi.advanceTimersByTimeAsync(100)));
    expect(coach.posts).toEqual([QUESTION]);
  });

  it('lets him ask again when the coach cannot be reached to say what it is doing', async () => {
    const coach = fakeCoach();
    coach.answering = QUESTION;
    const { user } = setup();
    await open(user);
    expect(box().disabled).toBe(true);

    coach.unreachable = true;
    await act(async () => void (await vi.advanceTimersByTimeAsync(5_000)));

    expect(await screen.findByText(/could not load your conversation/i)).toBeTruthy();
    expect(box().disabled).toBe(false);
  });
});

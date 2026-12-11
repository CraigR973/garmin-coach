import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WhatsChangedPage } from './WhatsChangedPage';

const apiFetchMock = vi.fn();

vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

const words = {
  title: "What's changed",
  intro: 'Every fix the app makes to itself, newest first.',
  empty: 'Nothing yet. When the app fixes something, it will show here.',
};

function envelope(entries: unknown[]) {
  return {
    data: { ...words, entries },
    meta: { generatedAtUtc: '2026-12-10T09:00:00+00:00' },
    errors: [],
  };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <WhatsChangedPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  apiFetchMock.mockReset();
});

describe('WhatsChangedPage (Batch 393)', () => {
  it('lists each change newest first, with a change taken back out said plainly', async () => {
    apiFetchMock.mockResolvedValue(
      envelope([
        {
          id: '9f8e7d6c-5b4a-4f3e-8d2c-1b0a9f8e7d6c',
          date: '9 Dec',
          what: 'A fault behind the scenes with your sessions coming in from Garmin is fixed.',
          why: "The app's own monitoring spotted it on 8 Dec.",
          undone: 'Taken back out on 9 Dec: it caused a problem, so things are back as they were.',
          shippedUtc: '2026-12-09T13:00:00+00:00',
        },
        {
          id: '1a2b3c4d-2e2f-4a3b-8c4d-5e6f7a8b9c0d',
          date: '7 Dec',
          what: 'A figure in your morning brief now matches your watch data.',
          why: "The app's daily check spotted it on 6 Dec.",
          undone: null,
          shippedUtc: '2026-12-07T14:00:00+00:00',
        },
      ]),
    );
    renderPage();

    const list = await screen.findByRole('list', { name: 'Changes, newest first' });
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(within(items[0]!).getByText('9 Dec')).toBeTruthy();
    expect(within(items[0]!).getByText(/Taken back out on 9 Dec/)).toBeTruthy();
    expect(within(items[1]!).getByText('A figure in your morning brief now matches your watch data.')).toBeTruthy();
    expect(within(items[1]!).queryByText(/Taken back out/)).toBeNull();
    expect(screen.getByText(words.intro)).toBeTruthy();
    expect(apiFetchMock).toHaveBeenCalledWith('/api/v1/changes');
  });

  it('says so when nothing has changed yet', async () => {
    apiFetchMock.mockResolvedValue(envelope([]));
    renderPage();
    expect(await screen.findByText(words.empty)).toBeTruthy();
    expect(screen.queryByRole('list', { name: 'Changes, newest first' })).toBeNull();
  });

  it('offers a retry when the changes cannot be read', async () => {
    apiFetchMock.mockRejectedValue(new Error('offline'));
    renderPage();
    expect(await screen.findByText('Changes unavailable')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
  });
});

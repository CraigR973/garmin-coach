import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import SuggestionsPage from './SuggestionsPage';

const request = vi.fn();
vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => request(...args),
  ApiRequestError: class extends Error {},
}));
const item = {
  id: '360d7ad1-e693-47c1-9a50-4f5ea8bfdf65',
  version: 2,
  status: 'ready',
  source: 'pass_on',
  note: 'Is that from my watch?',
  createdUtc: '2026-12-21T17:00:00Z',
  route: 'automatic',
  finding: 'The label is unclear.',
  change: 'Include the source.',
  before: 'Sleep score',
  after: 'Garmin sleep score',
};
function show(items: unknown[]) {
  request.mockResolvedValue({ data: { items } });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SuggestionsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
afterEach(() => {
  cleanup();
  request.mockReset();
});

it('submits trimmed text with a replay key', async () => {
  show([]);
  const input = await screen.findByLabelText('What would you like to be different?');
  fireEvent.change(input, { target: { value: '  Please show the label  ' } });
  fireEvent.click(screen.getByText('Send suggestion'));
  await waitFor(() => expect(request.mock.calls[1]).toBeDefined());
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({
    note: 'Please show the label',
    requestId: expect.any(String),
  });
});

it.each([
  ['Yes, do it', 'approve'],
  ['Leave it', 'leave'],
  ['Change it', 'revise'],
])('binds %s to the displayed version', async (label, action) => {
  show([item]);
  expect(await screen.findByText(item.after)).toBeTruthy();
  fireEvent.click(screen.getByText(label));
  if (action === 'revise') {
    fireEvent.change(screen.getByLabelText('What would you like to change?'), {
      target: { value: 'Please make it bold.' },
    });
    fireEvent.click(screen.getByText('Send changes'));
  }
  await waitFor(() => expect(request.mock.calls[1]).toBeDefined());
  expect(request.mock.calls[1][0]).toBe('/api/v1/suggestions/' + item.id + '/decision');
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({
    version: 2,
    action,
    ...(action === 'revise' ? { note: 'Please make it bold.' } : {}),
  });
});

it('shows the hand-off and removes decision buttons after approval', async () => {
  show([{ ...item, status: 'craig' }]);
  expect(await screen.findByText('You said yes. The change is waiting for Craig.')).toBeTruthy();
  expect(screen.queryByText('Yes, do it')).toBeNull();
});

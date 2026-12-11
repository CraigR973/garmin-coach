import { describe, expect, it } from 'vitest';

import { whatsChangedEnvelopeSchema } from './schemas';

const envelope = {
  data: {
    title: "What's changed",
    intro: 'Every fix the app makes to itself, newest first.',
    empty: 'Nothing yet. When the app fixes something, it will show here.',
    entries: [
      {
        id: '1a2b3c4d-2e2f-4a3b-8c4d-5e6f7a8b9c0d',
        date: '9 Dec',
        what: 'A figure in your morning brief now matches your watch data.',
        why: "The app's daily check spotted it on 7 Dec.",
        undone: null,
        shippedUtc: '2026-12-09T14:00:00+00:00',
      },
    ],
  },
  meta: { generatedAtUtc: '2026-12-10T09:00:00+00:00' },
  errors: [],
};

describe("whatsChangedEnvelopeSchema (Batch 393)", () => {
  it('reads what the API serves', () => {
    const parsed = whatsChangedEnvelopeSchema.parse(envelope);
    expect(parsed.data.entries[0]?.undone).toBeNull();
  });

  it('reads a change taken back out', () => {
    const undone = structuredClone(envelope);
    undone.data.entries[0]!.undone =
      'Taken back out on 9 Dec: it caused a problem, so things are back as they were.' as never;
    expect(whatsChangedEnvelopeSchema.parse(undone).data.entries[0]?.undone).toContain('Taken back out');
  });

  it('refuses a time with no offset and an empty sentence', () => {
    const naive = structuredClone(envelope);
    naive.data.entries[0]!.shippedUtc = '2026-12-09T14:00:00';
    expect(whatsChangedEnvelopeSchema.safeParse(naive).success).toBe(false);
    const blank = structuredClone(envelope);
    blank.data.entries[0]!.what = '';
    expect(whatsChangedEnvelopeSchema.safeParse(blank).success).toBe(false);
  });
});

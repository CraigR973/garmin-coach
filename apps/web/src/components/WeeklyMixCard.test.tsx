import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { WeeklyMix } from '@coach/shared';
import { WeeklyMixCard } from './WeeklyMixCard';

const baseMix: WeeklyMix = {
  weekStart: '2026-07-06',
  subjectDate: '2026-07-07',
  buckets: [
    { bucket: 'vo2', label: 'VO2', target: 1, done: 0, due: 1, remainingPlanned: 0, atRisk: true },
    { bucket: 'sweet_spot', label: 'Sweet Spot', target: 1, done: 1, due: 0, remainingPlanned: 0, atRisk: false },
    { bucket: 'z2', label: 'Zone 2', target: 3, done: 1, due: 2, remainingPlanned: 2, atRisk: false },
  ],
  shortfall: null,
};

describe('WeeklyMixCard', () => {
  it('renders each bucket as a done/target chip', () => {
    render(<WeeklyMixCard mix={baseMix} />);
    expect(screen.getByText(/This week's mix/i)).not.toBeNull();
    expect(screen.getByText(/VO2 0\/1/)).not.toBeNull();
    expect(screen.getByText(/Sweet Spot 1\/1/)).not.toBeNull();
    expect(screen.getByText(/Zone 2 1\/3/)).not.toBeNull();
  });

  // Batch 415: "VO2 0/1 → Sat" read as a move already made, with no button to make it.
  // Wording signed off by Craig, 28 Dec 2026 (docs/drafts/2026-12-28-batch-415-wording.md).
  describe('a move on offer', () => {
    const move = {
      bucket: 'vo2',
      label: 'VO2',
      workoutId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      moveToDate: '2026-07-11',
      moveToWeekday: 'Saturday',
      message:
        "Not moved yet: your VO2 session is still on Tuesday. Swap it with Saturday's easy ride and you keep both this week.",
    };

    it('asks on the chip, says it has not moved, and makes the move in one tap', async () => {
      const onMove = vi.fn();
      render(<WeeklyMixCard mix={{ ...baseMix, move }} showShortfall onMove={onMove} />);

      expect(screen.getByText('VO2 0/1, move to Sat?')).toBeTruthy();
      expect(screen.getByText('Sweet Spot 1/1')).toBeTruthy();
      expect(screen.getByText(move.message)).toBeTruthy();
      await userEvent.click(screen.getByRole('button', { name: 'Move it to Saturday' }));
      expect(onMove).toHaveBeenCalledWith(move);
    });

    it('holds the button while a move is being made', () => {
      render(<WeeklyMixCard mix={{ ...baseMix, move }} showShortfall onMove={vi.fn()} moving />);
      expect(screen.getByRole('button', { name: 'Move it to Saturday' })).toHaveProperty('disabled', true);
    });

    it('shows only the chip on Home, where the action card holds the button', () => {
      render(<WeeklyMixCard mix={{ ...baseMix, move }} />);
      expect(screen.getByText('VO2 0/1, move to Sat?')).toBeTruthy();
      expect(screen.queryByText(/Not moved yet/)).toBeNull();
      expect(screen.queryByRole('button')).toBeNull();
    });

    it('never shows an arrow, even for a shortfall an older server still calls moved', () => {
      const mix: WeeklyMix = {
        ...baseMix,
        shortfall: {
          bucket: 'vo2',
          label: 'VO2',
          repatched: true,
          moveToWeekday: 'Saturday',
          moveToDate: '2026-07-11',
          message: 'moving it to Saturday',
        },
      };
      render(<WeeklyMixCard mix={mix} />);
      expect(screen.getByText('VO2 0/1')).toBeTruthy();
      expect(screen.queryByText(/→/)).toBeNull();
    });
  });

  it('renders the shortfall message when showShortfall is set (Plan page)', () => {
    const mix: WeeklyMix = {
      ...baseMix,
      shortfall: {
        bucket: 'vo2',
        label: 'VO2',
        repatched: false,
        moveToWeekday: null,
        moveToDate: null,
        message:
          "No VO2 session this week. That's the right call while you're recovering, not a gap to make up.",
      },
    };
    render(<WeeklyMixCard mix={mix} showShortfall onMove={vi.fn()} />);
    expect(screen.getByText(/No VO2 session this week\./)).not.toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
  });

  // Batch 299: under the graded verdict an Amber eases today's hard intervals a zone at
  // full length, so the session is still in the week. Signed off by Craig on Mark's
  // behalf, 1 Oct 2026.
  it('renders the eased line on the Plan page, and no shortfall beside it', () => {
    const eased =
      "Today's Sweet Spot session is eased, not lost: its hard intervals drop a zone and it keeps its full length.";
    const mix: WeeklyMix = {
      ...baseMix,
      eased: { bucket: 'sweet_spot', label: 'Sweet Spot', message: eased },
    };
    render(<WeeklyMixCard mix={mix} showShortfall />);
    expect(screen.getByText(eased)).not.toBeNull();
    expect(screen.queryByText(/session short|No Sweet Spot session/)).toBeNull();
    expect(screen.queryByText(/→/)).toBeNull();
  });

  it('keeps the eased line off Home, as it does the shortfall', () => {
    const mix: WeeklyMix = {
      ...baseMix,
      eased: { bucket: 'sweet_spot', label: 'Sweet Spot', message: 'eased, not lost' },
    };
    render(<WeeklyMixCard mix={mix} />);
    expect(screen.queryByText(/eased, not lost/)).toBeNull();
  });

  it('renders nothing when there are no bike sessions in the week', () => {
    const { container } = render(<WeeklyMixCard mix={{ ...baseMix, buckets: [] }} />);
    expect(container.firstChild).toBeNull();
  });

  // Batch 217: Mark asked where a target of two VO2 sessions came from. The chip
  // alone cannot say; the disclosure can.
  it('folds each bucket basis behind a disclosure', () => {
    const mix: WeeklyMix = {
      ...baseMix,
      buckets: baseMix.buckets.map((bucket) => ({
        ...bucket,
        basis: `Counted from your own plan: ${bucket.target} ${bucket.label}.`,
      })),
    };
    render(<WeeklyMixCard mix={mix} />);
    expect(screen.getByText(/Where these numbers come from/i)).not.toBeNull();
    expect(screen.getByText(/Counted from your own plan: 1 VO2\./)).not.toBeNull();
    expect(screen.getByText(/Counted from your own plan: 3 Zone 2\./)).not.toBeNull();
  });

  it('hides the disclosure entirely on a stored read that predates the basis', () => {
    render(<WeeklyMixCard mix={baseMix} />);
    expect(screen.queryByText(/Where these numbers come from/i)).toBeNull();
  });
});

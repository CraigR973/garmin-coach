import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { TodaysCall } from '@coach/shared';
import { describe, expect, it } from 'vitest';
import { NOT_READY_CALL } from '@/lib/todaysCall';
import { TodaysCallHero } from './TodaysCallHero';

// Batch 313: the hero renders the stored call word for word, in its look. The words
// themselves are pinned on the server (test_batch_313_todays_call.py), which picks them.
const call = (overrides: Partial<TodaysCall>): TodaysCall => ({
  state: 1,
  key: 'green_light',
  headline: 'Green light',
  line: "You're recovered. Today's session is on as written. Make it count.",
  reading: 'recovered',
  readingWords: 'Recovered',
  look: 'go',
  ...overrides,
});

describe('TodaysCallHero', () => {
  it.each([
    ['go', call({})],
    [
      'adjust',
      call({
        state: 5,
        key: 'take_the_edge_off',
        headline: 'Take the edge off',
        line: "There's some fatigue about. Ride the full session with the hard efforts eased a zone; easy riding stays as planned.",
        reading: 'some_fatigue',
        readingWords: 'Some fatigue',
        look: 'adjust',
      }),
    ],
    [
      'recover',
      call({
        state: 8,
        key: 'recovery_day',
        headline: 'Recovery day',
        line: "Your body's still recovering. The hard session will do more for you on a fresher day — today, rest or an easy spin.",
        reading: 'still_recovering',
        readingWords: 'Still recovering',
        look: 'recover',
      }),
    ],
    [
      'warning',
      call({
        state: 11,
        key: 'no_training',
        headline: 'No training today',
        line: "The symptoms you've reported rule out training today.",
        reading: 'still_recovering',
        readingWords: 'Still recovering',
        look: 'warning',
      }),
    ],
  ])('renders a %s call word for word, with its reading as the chip', (look, shown) => {
    render(<TodaysCallHero call={shown} dateLabel="Wednesday 7 October" />);

    const hero = screen.getByRole('region', { name: "Today's call" });
    expect(hero.getAttribute('data-look')).toBe(look);
    expect(hero.getAttribute('data-state')).toBe(String(shown.state));
    expect(screen.getByText(shown.headline)).toBeTruthy();
    expect(screen.getByText(shown.line)).toBeTruthy();
    expect(screen.getByText(shown.readingWords)).toBeTruthy();
    expect(screen.getByTestId(`call-icon-${look}`)).toBeTruthy();
    expect(screen.getByTestId('call-mark-ring')).toBeTruthy();
    expect(hero.textContent ?? '').not.toMatch(/\b(amber|red|verdict)\b/i);
  });

  // Batch 415: signed off by Craig, 28 Dec 2026 (docs/drafts/2026-12-28-batch-415-wording.md).
  describe("a later day's move", () => {
    const restDay = call({
      state: 14,
      key: 'rest_day',
      headline: 'Rest day',
      line: "Well timed — your body's still recovering, and rest is exactly what it needs.",
      reading: 'still_recovering',
      readingWords: 'Still recovering',
      look: 'recover',
      weekMove: "One for the week: swap tomorrow's hard session with Saturday's easy ride.",
    });

    it('keeps the headline and adds one sentence, saying where its button is', () => {
      render(<TodaysCallHero call={restDay} moveBelow />);

      expect(screen.getByText('Rest day')).toBeTruthy();
      expect(screen.getByText(restDay.line)).toBeTruthy();
      expect(screen.getByTestId('call-week-move').textContent).toBe(
        "One for the week: swap tomorrow's hard session with Saturday's easy ride. The button's below.",
      );
    });

    it('does not point to a button that is not on the screen', () => {
      render(<TodaysCallHero call={restDay} />);
      expect(screen.getByTestId('call-week-move').textContent).toBe(restDay.weekMove);
    });

    it('stays while the move is on offer after today is done', () => {
      render(<TodaysCallHero call={restDay} completedLine="Easy ride logged." moveBelow />);
      expect(screen.getByText('Easy ride logged.')).toBeTruthy();
      expect(screen.getByTestId('call-week-move')).toBeTruthy();
    });

    it('is absent from a call with no move', () => {
      render(<TodaysCallHero call={call({})} moveBelow />);
      expect(screen.queryByTestId('call-week-move')).toBeNull();
    });
  });

  it('puts the greeting in front of the line on Home', () => {
    render(<TodaysCallHero call={call({})} lead="Good morning, Mark." />);

    expect(
      screen.getByText("Good morning, Mark. You're recovered. Today's session is on as written. Make it count."),
    ).toBeTruthy();
  });

  it('shows the not-ready call when no morning is stored', () => {
    render(<TodaysCallHero call={null} />);

    expect(screen.getByRole('region', { name: "Today's call" }).getAttribute('data-state')).toBe('17');
    expect(screen.getByText(NOT_READY_CALL.headline)).toBeTruthy();
    expect(screen.getByText("Today's call lands once your overnight data has synced.")).toBeTruthy();
    expect(screen.getByText('Waiting for data')).toBeTruthy();
  });

  it('keeps the date and the chip at the raised readable floor (Batch 127)', () => {
    render(<TodaysCallHero call={call({})} dateLabel="Saturday 20 June" />);

    expect(screen.getByText('Saturday 20 June').className).toContain('text-xs');
    expect(screen.getByText('Recovered').className).toContain('text-xs');
  });

  // Batch 317: the stored one-line reason, with his numbers, under the call.
  it('shows no reading chip under "Easy riding only" (Batch 339)', () => {
    render(
      <TodaysCallHero
        call={call({
          state: 19,
          key: 'easy_riding_only',
          headline: 'Easy riding only',
          line: "Until you've spoken to your GP or 111 about the chest or heart symptoms you reported, keep any riding easy and swap strength for gentle mobility.",
          look: 'recover',
        })}
      />,
    );
    expect(screen.getByText('Easy riding only')).toBeTruthy();
    expect(screen.queryByText('Recovered')).toBeNull();
  });

  it('shows why, in his numbers, under the call', () => {
    const reason =
      'One thing is clearly off: your HRV has been well below your usual this week (39 ms against 46).';
    render(<TodaysCallHero call={call({})} reason={reason} />);

    expect(screen.getByTestId('call-reason').textContent).toBe(reason);
  });

  // Batch 404: a holiday as the likely cause, under the reason. Dates invented.
  it('shows the holiday as the likely cause under the reason', () => {
    const reason = 'One thing is clearly off: your HRV has been below your usual this week (39 ms against 46).';
    const cause =
      'Your holiday is the most likely reason your HRV is off; it should be back in your usual range by 12 Mar.';
    render(<TodaysCallHero call={call({})} reason={reason} cause={cause} />);

    expect(screen.getByTestId('call-reason').textContent).toBe(reason);
    expect(screen.getByTestId('call-cause').textContent).toBe(cause);
  });

  it('shows no cause without a reason above it', () => {
    render(
      <TodaysCallHero
        call={call({})}
        reason={null}
        cause="Your holiday is the most likely reason your HRV is off; it should be back in your usual range by 12 Mar."
      />,
    );

    expect(screen.queryByTestId('call-cause')).toBeNull();
  });

  // Batch 406: his first mornings home after a holiday, after the reason and the cause.
  it('shows which of his first mornings home it is after the reason and the cause', () => {
    const reason = 'Everything is in your usual range.';
    const cause =
      'Your holiday is the most likely reason your HRV is off; it should be back in your usual range by 12 Mar.';
    const back = 'Day 2 of 3 back from your holiday: hard efforts are eased a zone on each of these mornings.';
    render(<TodaysCallHero call={call({})} reason={reason} cause={cause} back={back} />);

    expect(screen.getByTestId('call-return').textContent).toBe(back);
    const order = [...document.querySelectorAll('[data-testid^="call-"]')].map((node) =>
      node.getAttribute('data-testid'),
    );
    expect(order.indexOf('call-cause')).toBeLessThan(order.indexOf('call-return'));
    expect(order.indexOf('call-reason')).toBeLessThan(order.indexOf('call-cause'));
  });

  it('shows the return line on a morning with no reason, and none when there is no line', () => {
    const back = 'Day 1 of 3 back from your holiday: hard efforts are eased a zone on each of these mornings.';
    const { unmount } = render(<TodaysCallHero call={call({})} reason={null} back={back} />);
    expect(screen.getByTestId('call-return').textContent).toBe(back);
    unmount();

    render(<TodaysCallHero call={call({})} reason="Everything is in your usual range." back={null} />);
    expect(screen.queryByTestId('call-return')).toBeNull();
  });

  it('shows no reason line when the morning has none', () => {
    render(<TodaysCallHero call={call({})} reason={null} />);

    expect(screen.queryByTestId('call-reason')).toBeNull();
  });

  it('lets the insufficient-data message replace the line', () => {
    render(<TodaysCallHero call={call({})} line="Not enough overnight data to judge today." />);

    expect(screen.getByText('Not enough overnight data to judge today.')).toBeTruthy();
  });

  it('renders an optional feel recap inside the hero', () => {
    render(
      <MemoryRouter>
        <TodaysCallHero
          call={call({})}
          recap={{
            title: 'How you feel today',
            text: 'You said: OK · a bit more tired',
            ctaLabel: 'Change',
            ctaTo: '/check-in',
          }}
        />
      </MemoryRouter>,
    );

    expect(screen.getByText('How you feel today')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Change' }).getAttribute('href')).toBe('/check-in');
  });
});


describe('after a ride is logged (Batch 372)', () => {
  it('shows Done with the existing colour and reason instead of the morning instruction', () => {
    render(<TodaysCallHero call={call({})} completedLine="Long Zone 2 logged." reason="Your usual numbers." />);
    expect(screen.getByText('Done')).toBeTruthy();
    expect(screen.getByText('Long Zone 2 logged.')).toBeTruthy();
    expect(screen.queryByText(/Make it count/)).toBeNull();
    expect(screen.getByTestId('todays-call').getAttribute('data-look')).toBe('go');
    expect(screen.getByText('Your usual numbers.')).toBeTruthy();
  });

  it('keeps an active medical warning after the ride', () => {
    render(<TodaysCallHero call={call({ look: 'warning', headline: 'Please get checked', line: 'Speak to your GP today.' })} completedLine="Easy ride logged." />);
    expect(screen.getByText('Please get checked')).toBeTruthy();
    expect(screen.getByText('Speak to your GP today.')).toBeTruthy();
    expect(screen.getByText('Done. Easy ride logged.')).toBeTruthy();
  });
});

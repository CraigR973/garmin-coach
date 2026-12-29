import { ArrowLeftRight, Target } from 'lucide-react';
import type { WeeklyMix, WeeklyMixMove } from '@coach/shared';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

/** Batch 70 (#143): the week's protected quality mix (VO2 / Sweet-Spot / Zone-2)
 *  as done/target chips — at-risk buckets flagged amber, met buckets green.
 *  `showShortfall` additionally renders the coach's note (used on the Plan page, where
 *  the verdict text isn't shown).
 *
 *  Batch 415 (Craig, 28 Dec 2026, docs/drafts/2026-12-28-batch-415-wording.md): while the
 *  morning's move is on offer the chip asks ("VO2 0/1, move to Sat?"), the note says it has
 *  not moved yet, and `onMove` puts the button for it here. The chip used to read "→ Sat",
 *  which reads as done, with nothing on the page to do it with.
 *
 *  Batch 217 adds the disclosure. Mark asked where a target of two VO2 sessions
 *  came from, and the chip alone could not tell him: the
 *  target is a count of the sessions his own plan carries that week, not a
 *  standing quota. Each bucket now carries that sentence, folded away so the chip
 *  row stays scannable and the answer is one tap rather than a conversation. */
export function WeeklyMixCard({
  mix,
  showShortfall = false,
  onMove,
  moving = false,
  className,
}: {
  mix: WeeklyMix;
  showShortfall?: boolean;
  onMove?: (move: WeeklyMixMove) => void;
  moving?: boolean;
  className?: string;
}) {
  const buckets = mix.buckets ?? [];
  if (buckets.length === 0) return null;
  const move = mix.move ?? null;
  // Batch 299: an eased session is still in the week; its note takes the shortfall's
  // place, since the two never come together. Batch 415: nor does either come with a move.
  const note = move?.message ?? mix.shortfall?.message ?? mix.eased?.message ?? null;
  // A pre-217 stored read carries no basis; the disclosure disappears rather
  // than rendering an empty shell.
  const bases = buckets.flatMap((bucket) =>
    bucket.basis ? [{ bucket: bucket.bucket, basis: bucket.basis }] : [],
  );

  return (
    <div className={cn('rounded-xl border border-border bg-surface px-3 py-3 text-sm', className)}>
      <p className="mb-2 flex items-center gap-1.5 font-medium text-text-primary">
        <Target className="h-4 w-4 text-primary" aria-hidden />
        This week&apos;s mix
      </p>
      <div className="flex flex-wrap gap-2">
        {buckets.map((bucket) => {
          const met = bucket.done >= bucket.target && bucket.target > 0;
          return (
            <span
              key={bucket.bucket}
              className={cn(
                'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium',
                bucket.atRisk
                  ? 'border-warning/40 bg-warning/10 text-warning-text'
                  : met
                    ? 'border-success/30 bg-success/10 text-success-text'
                    : 'border-border text-text-secondary',
              )}
            >
              {bucket.label} {bucket.done}/{bucket.target}
              {move?.bucket === bucket.bucket ? `, move to ${move.moveToWeekday.slice(0, 3)}?` : null}
            </span>
          );
        })}
      </div>
      {bases.length > 0 ? (
        <details className="group mt-2">
          <summary className="tap-target flex cursor-pointer items-center text-sm font-medium text-text-muted transition hover:text-text-secondary">
            Where these numbers come from
          </summary>
          <ul className="mt-2 space-y-1.5 border-l border-border pl-3 text-xs text-text-secondary">
            {bases.map(({ bucket, basis }) => (
              <li key={bucket}>{basis}</li>
            ))}
          </ul>
        </details>
      ) : null}
      {showShortfall && note ? <p className="mt-2 text-xs text-text-secondary">{note}</p> : null}
      {move && onMove ? (
        <Button type="button" size="sm" className="mt-3" disabled={moving} onClick={() => onMove(move)}>
          <ArrowLeftRight className="h-4 w-4" aria-hidden />
          Move it to {move.moveToWeekday}
        </Button>
      ) : null}
    </div>
  );
}

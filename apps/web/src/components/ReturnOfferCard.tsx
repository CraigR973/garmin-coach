import { useState } from 'react';
import { History } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { apiFetch } from '@/lib/api';
import { friendlyError } from '@/lib/friendlyError';

/** One future key session in the offer: changed to an earlier week's, or kept as he set it. */
export interface ReturnOfferChange {
  plannedWorkoutId: string;
  workoutDate: string;
  kept: boolean;
  line: string;
}

/** Batch 408: what "pick up where you left off" would change (the server writes every word). */
export interface ReturnOffer {
  lastHardWeekStart: string;
  title: string;
  body: string;
  showLabel: string;
  notNowLabel: string;
  previewHeading: string;
  applyLabel: string;
  doneLine: string;
  fingerprint: string;
  changes: ReturnOfferChange[];
}

interface Envelope<T> {
  data: T;
}

export const RETURN_OFFER_KEY = ['return-offer'] as const;
const PATH = '/api/v1/restructure/return-offer';

/** Batch 408 (Craig's option c, 24 Dec 2026): after a break, Home offers to pick up from his
 *  last hard week. "Show me" lists each hard session before and after; "Use this plan"
 *  changes them in one tap (his tap is the approval, and the changed rides go to Zwift);
 *  "Not now" puts it aside for this break. Every word comes from the server. */
export function ReturnOfferCard() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const query = useQuery({
    queryKey: RETURN_OFFER_KEY,
    queryFn: () => apiFetch<Envelope<ReturnOffer | null>>(PATH).then((envelope) => envelope.data),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: RETURN_OFFER_KEY });
    void queryClient.invalidateQueries({ queryKey: ['daily-loop'] });
    void queryClient.invalidateQueries({ queryKey: ['week-ahead'] });
  };
  const apply = useMutation({
    mutationFn: (fingerprint: string) =>
      apiFetch<Envelope<{ doneLine: string }>>(`${PATH}/apply`, {
        method: 'POST',
        body: JSON.stringify({ fingerprint }),
      }),
    onSuccess: (envelope) => {
      setDone(envelope.data.doneLine);
      refresh();
    },
    onError: (error) => {
      toast.error(friendlyError(error));
      refresh();
    },
  });
  const dismiss = useMutation({
    mutationFn: (lastHardWeekStart: string) =>
      apiFetch(`${PATH}/dismiss`, {
        method: 'POST',
        body: JSON.stringify({ lastHardWeekStart }),
      }),
    onSuccess: refresh,
    onError: (error) => toast.error(friendlyError(error)),
  });

  if (done) {
    return (
      <Card className="border-primary/30 bg-primary/5" role="status" data-testid="return-offer-done">
        <CardContent className="py-4 text-sm text-text-primary">{done}</CardContent>
      </Card>
    );
  }
  const offer = query.data;
  if (!offer) return null;
  const busy = apply.isPending || dismiss.isPending;

  return (
    <Card className="border-primary/30 bg-primary/5" role="status" data-testid="return-offer">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <History className="h-5 w-5 text-primary" aria-hidden />
          {offer.title}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm leading-6 text-text-secondary">
        <p>{offer.body}</p>
        {open ? (
          <div className="space-y-2" data-testid="return-offer-preview">
            <p className="font-medium text-text-primary">{offer.previewHeading}</p>
            <ul className="space-y-1 text-text-primary">
              {offer.changes.map((change) => (
                <li key={change.plannedWorkoutId}>{change.line}</li>
              ))}
            </ul>
            <Button type="button" disabled={busy} onClick={() => apply.mutate(offer.fingerprint)}>
              {offer.applyLabel}
            </Button>
          </div>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {open ? null : (
            <Button type="button" disabled={busy} onClick={() => setOpen(true)}>
              {offer.showLabel}
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() => dismiss.mutate(offer.lastHardWeekStart)}
          >
            {offer.notNowLabel}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

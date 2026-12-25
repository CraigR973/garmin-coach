import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Check, MessageSquarePlus, Pencil } from 'lucide-react';
import { z } from 'zod';
import { PageHeader } from '@/components/PageHeader';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Textarea } from '@/components/ui/textarea';
import { apiFetch, ApiRequestError } from '@/lib/api';

const path = '/api/v1/suggestions';
const key = ['suggestions'];
const itemSchema = z.object({
  id: z.guid(),
  version: z.number().int().positive(),
  createdUtc: z.string(),
  status: z.string(),
  note: z.string(),
  revision: z.string().optional(),
  source: z.enum(['suggestion', 'pass_on', 'correction']),
  coaching: z.boolean().optional(),
  route: z.enum(['automatic', 'craig']).optional(),
  finding: z.string().optional(),
  change: z.string().optional(),
  before: z.string().optional(),
  after: z.string().optional(),
  emphasis: z.boolean().optional(),
  answer: z.string().optional(),
});
const response = z.object({ data: z.object({ items: z.array(itemSchema) }) });
type Item = z.infer<typeof itemSchema>;
const sources = {
  suggestion: 'You suggested this',
  pass_on: 'You told the coach',
  correction: 'You left a note with a rating',
};
const states: Record<string, string> = {
  deferred: 'Your suggestion is saved. We’ll pick it up tomorrow.',
  delayed: 'There’s a delay. You don’t need to send it again.',
  needs_review: 'We need more information to show you an example. Craig will check it.',
  approved: 'You said yes. The change is waiting for checks.',
  craig: 'You said yes. The change is waiting for Craig.',
  held: 'The change didn’t pass its checks. Craig will take a look.',
  left: 'You left this suggestion. Nothing will change.',
  shipped: 'This change is live.',
  undone: 'This change has been taken back out.',
};
// Batch 410: a coaching or health suggestion the app handed to Craig. A round that
// stalled, or one that is not about coaching, keeps the needs_review line above.
const coachingHandOver = 'This needs Craig’s decision. He’ll get back to you.';
// Craig answered with the operator command: a left one carries his reason.
const answered = 'answered';
const settled = (status: string) => status in states || status === 'ready' || status === answered;

function useSave(url: string, done: () => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (payload: object) =>
      apiFetch(url, {
        method: 'POST',
        body: JSON.stringify(payload),
        cache: 'no-store',
      }),
    retry: false,
    onSuccess: async () => {
      done();
      await client.invalidateQueries({ queryKey: key });
    },
  });
}

function SaveProblem({ error }: { error: Error | null }) {
  const client = useQueryClient();
  if (!error) return null;
  const stale = error instanceof ApiRequestError && error.status === 409;
  return (
    <div role="alert" className="space-y-2 text-sm">
      <p>
        {stale
          ? 'There’s a newer version. Read it before you decide.'
          : 'We couldn’t confirm that was saved.'}
      </p>
      <Button variant="outline" onClick={() => client.invalidateQueries({ queryKey: key })}>
        {stale ? 'Show latest' : 'Check again'}
      </Button>
    </div>
  );
}

function Thread({ item }: { item: Item }) {
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState('');
  const save = useSave(path + '/' + item.id + '/decision', () => setEditing(false));
  const ready = item.status === 'ready' && item.route && item.change && item.before && item.after;
  const waiting = item.revision
    ? 'Your changes are saved. A new example is on the way.'
    : 'Your suggestion is saved. It may take a few minutes to put together an example.';
  return (
    <Card>
      <CardContent className="space-y-4 break-words pt-5 text-sm text-text-primary">
        <div className="space-y-1">
          <p className="text-xs text-text-secondary">
            {sources[item.source]} ·{' '}
            {new Date(item.createdUtc).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}
          </p>
          <p className="whitespace-pre-wrap font-medium">{item.note}</p>
          {item.revision && <p className="whitespace-pre-wrap">{item.revision}</p>}
        </div>
        {item.change && item.status !== 'left' && (
          <div className="space-y-3">
            <div>
              <h3 className="font-semibold">What we found</h3>
              <p>{item.finding}</p>
            </div>
            <div>
              <h3 className="font-semibold">What would change</h3>
              <p>{item.change}</p>
            </div>
            <dl className="divide-y divide-border rounded-xl border border-border bg-surface-elevated">
              <div className="p-3">
                <dt className="mb-1 text-xs text-text-secondary">How it looks now</dt>
                <dd>{item.before}</dd>
              </div>
              <div className="p-3">
                <dt className="mb-1 text-xs text-text-secondary">How it could look</dt>
                <dd>
                  {item.emphasis ? (
                    <>
                      <strong>{item.after?.split(' · ')[0]}</strong> ·{' '}
                      {item.after?.split(' · ').slice(1).join(' · ')}
                    </>
                  ) : (
                    item.after
                  )}
                </dd>
              </div>
            </dl>
            <p className="text-xs text-text-secondary">
              This is an example using your information. Your coach may word it differently.
            </p>
          </div>
        )}
        {ready ? (
          <>
            <p>
              {item.coaching
                ? 'This could change your coaching or health advice. Craig needs to check it first.'
                : item.route === 'automatic'
                  ? 'If you say yes, the app will check the change before it goes live.'
                  : 'If you say yes, Craig will review the change before anything happens.'}
            </p>
            <fieldset disabled={save.isPending} className="space-y-2">
              {editing ? (
                <>
                  <label htmlFor={item.id}>What would you like to change?</label>
                  <Textarea
                    id={item.id}
                    maxLength={1200}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                  <Button
                    className="w-full"
                    disabled={!note.trim()}
                    onClick={() =>
                      save.mutate({ action: 'revise', version: item.version, note: note.trim() })
                    }
                  >
                    Send changes
                  </Button>
                  <Button variant="outline" className="w-full" onClick={() => setEditing(false)}>
                    Cancel
                  </Button>
                </>
              ) : (
                <>
                  <Button
                    className="w-full"
                    onClick={() => save.mutate({ action: 'approve', version: item.version })}
                  >
                    <Check size={16} /> Yes, do it
                  </Button>
                  <div className="grid grid-cols-2 gap-2 pr-9 sm:pr-0 [&>button]:px-2">
                    <Button variant="outline" onClick={() => setEditing(true)}>
                      <Pencil size={15} /> Change it
                    </Button>
                    <Button
                      variant="subtle"
                      onClick={() => save.mutate({ action: 'leave', version: item.version })}
                    >
                      Leave it
                    </Button>
                  </div>
                </>
              )}
              <SaveProblem error={save.error} />
            </fieldset>
          </>
        ) : item.status === answered ? (
          <div role="status" className="space-y-1">
            <p className="text-xs text-text-secondary">Craig’s answer:</p>
            <p className="whitespace-pre-wrap">{item.answer}</p>
          </div>
        ) : (
          <p role="status" className="text-text-secondary">
            {item.status === 'needs_review' && item.coaching
              ? coachingHandOver
              : (states[item.status] ?? waiting)}
          </p>
        )}
        {item.status === 'shipped' && (
          <Link className="underline" to="/changes">
            See what’s changed
          </Link>
        )}
      </CardContent>
    </Card>
  );
}

export default function SuggestionsPage() {
  const [note, setNote] = useState('');
  const [writing, setWriting] = useState(false);
  const [requestId, setId] = useState(() => crypto.randomUUID());
  const query = useQuery({
    queryKey: key,
    gcTime: 0,
    queryFn: async () => response.parse(await apiFetch(path, { cache: 'no-store' })).data.items,
    refetchInterval: (q) =>
      q.state.data?.some((i) => !settled(i.status)) ? 10000 : 45000,
  });
  const save = useSave(path, () => {
    setNote('');
    setWriting(false);
    setId(crypto.randomUUID());
  });
  return (
    <div className="space-y-5 pb-16 sm:pb-0">
      <PageHeader title="Suggestions" />
      {query.isPending && <p role="status">Loading suggestions…</p>}
      {query.data?.length === 0 && (
        <p className="text-sm text-text-secondary">
          You can suggest a change here. Notes you save with a rating and points the coach passes on to Craig
          will show here too.
        </p>
      )}
      {query.isError ? (
        <p role="alert">
          We couldn’t load your suggestions.{' '}
          <Button variant="outline" onClick={() => query.refetch()}>
            Try again
          </Button>
        </p>
      ) : (
        query.data && (
          <>
            {query.data.length > 0 && !writing ? (
              <Button variant="outline" className="w-full" onClick={() => setWriting(true)}>
                <MessageSquarePlus size={18} /> Suggest a change
              </Button>
            ) : (
              <Card>
                <CardContent className="space-y-3 pt-5">
                  <h2 className="flex items-center gap-2 font-semibold">
                    <MessageSquarePlus size={18} /> Suggest a change
                  </h2>
                  <label className="block text-sm" htmlFor="suggestion">
                    What would you like to be different?
                  </label>
                  <Textarea
                    id="suggestion"
                    rows={3}
                    maxLength={1800}
                    disabled={save.isPending}
                    value={note}
                    onChange={(e) => {
                      setNote(e.target.value);
                      if (save.isError) setId(crypto.randomUUID());
                    }}
                  />
                  <p className="text-xs text-text-secondary">
                    Only you can see this in the app. Craig can check it if he needs to. Claude helps put the
                    suggestion together.
                  </p>
                  <Button
                    className="w-full"
                    disabled={save.isPending || !note.trim()}
                    onClick={() => save.mutate({ requestId, note: note.trim() })}
                  >
                    Send suggestion
                  </Button>
                  <SaveProblem error={save.error} />
                  {query.data.length > 0 && (
                    <Button
                      variant="subtle"
                      className="w-full"
                      disabled={save.isPending}
                      onClick={() => setWriting(false)}
                    >
                      Cancel
                    </Button>
                  )}
                </CardContent>
              </Card>
            )}
            {query.data.length === 0 && (
              <p className="text-sm text-text-secondary">You haven’t suggested any changes yet.</p>
            )}
            {[...query.data]
              .sort((a, b) => Number(b.status === 'ready') - Number(a.status === 'ready'))
              .map((item) => (
                <Thread key={item.id + ':' + item.version} item={item} />
              ))}
          </>
        )
      )}
    </div>
  );
}

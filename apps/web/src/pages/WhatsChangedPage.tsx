import { useQuery } from '@tanstack/react-query';
import type { z } from 'zod';
import { whatsChangedEnvelopeSchema } from '@coach/shared';
import { PageHeader } from '@/components/PageHeader';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { apiFetch } from '@/lib/api';
import { friendlyError } from '@/lib/friendlyError';

/**
 * What's changed (Batch 393, G14 stage 5, Decision #529): every fix the app made to
 * itself, newest first, including any taken back out. The API writes every sentence
 * from fixed wording (services/whats_changed.py); this page adds only its own states.
 */

type WhatsChangedData = z.infer<typeof whatsChangedEnvelopeSchema>['data'];

async function fetchChanges() {
  const response = await apiFetch<unknown>('/api/v1/changes');
  return whatsChangedEnvelopeSchema.parse(response);
}

export function WhatsChangedPage() {
  const query = useQuery({ queryKey: ['whats-changed'], queryFn: fetchChanges });

  return (
    <div className="space-y-6">
      <PageHeader title="What's changed" />

      {query.isLoading ? (
        <Card>
          <CardHeader>
            <CardTitle>Loading the changes…</CardTitle>
          </CardHeader>
        </Card>
      ) : query.isError || !query.data ? (
        <Card>
          <CardHeader>
            <CardTitle>Changes unavailable</CardTitle>
            <CardDescription>{friendlyError(query.error)}</CardDescription>
          </CardHeader>
          <CardContent>
            <Button type="button" variant="outline" onClick={() => query.refetch()}>
              Try again
            </Button>
          </CardContent>
        </Card>
      ) : (
        <ChangesBody data={query.data.data} />
      )}
    </div>
  );
}

function ChangesBody({ data }: { data: WhatsChangedData }) {
  return (
    <div className="space-y-4">
      <p className="text-sm text-text-secondary">{data.intro}</p>
      {data.entries.length === 0 ? (
        <Card>
          <CardContent className="pt-5 text-sm text-text-primary">{data.empty}</CardContent>
        </Card>
      ) : (
        <ol className="space-y-3" aria-label="Changes, newest first">
          {data.entries.map((entry) => (
            <li key={entry.id}>
              <Card>
                <CardContent className="space-y-1 pt-5 text-sm">
                  <p className="text-xs font-medium text-text-secondary">{entry.date}</p>
                  <p className="text-text-primary">{entry.what}</p>
                  <p className="text-text-secondary">{entry.why}</p>
                  {entry.undone ? <p className="font-medium text-warning-text">{entry.undone}</p> : null}
                </CardContent>
              </Card>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

import { EmptyState, ErrorState, RelativeTime, Spinner } from '../../shell/components';
import { usePlanResults, type PlanItem } from './model';

export function ApplyLog({ planId, items }: { planId: string; items: PlanItem[] }) {
  const results = usePlanResults(planId);
  if (results.isLoading) return <Spinner label="Loading results" />;
  if (results.isError) return <ErrorState error={results.error} onRetry={() => void results.refetch()} />;
  const rows = results.data?.items ?? [];
  const labelOf = (id: string) => items.find((i) => i.id === id)?.fqn ?? id;

  return (
    <section className="bi-card" aria-label="Apply log">
      <h3>Apply log</h3>
      {rows.length === 0 ? (
        <EmptyState title="No results yet" description="Apply selected items to see the log here." />
      ) : (
        <table className="bi-table">
          <thead>
            <tr>
              <th scope="col">Time</th>
              <th scope="col">Object</th>
              <th scope="col">Status</th>
              <th scope="col">Error</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, idx) => (
              <tr key={`${r.item_id}-${idx}`} data-status={r.status}>
                <td>
                  <RelativeTime value={r.ts} />
                </td>
                <td className="bi-mono">{labelOf(r.item_id)}</td>
                <td>
                  <span className="bi-chip" data-tone={r.status === 'ok' ? 'success' : r.status === 'failed' ? 'danger' : 'muted'}>
                    {r.status}
                  </span>
                </td>
                <td className="bi-mono">{r.error ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, Spinner, errorMessage } from '../../shell/components';
import { GOV_TAGS, qk } from './api';
import type { HistoryRow, Items } from './types';

export function HistoryTab({ fqn }: { fqn: string }) {
  const q = useQuery({
    queryKey: qk.history(fqn),
    queryFn: () => api.get<Items<HistoryRow>>(`${GOV_TAGS}/history`, { fqn }),
    retry: false,
  });
  if (q.isLoading) return <Spinner label="Loading history" />;
  if (q.error) return <div className="gm-error">{errorMessage(q.error)}</div>;
  const rows = q.data?.items ?? [];
  if (rows.length === 0) {
    return <EmptyState title="No changes yet" description="Tag and contact edits on this object appear here." />;
  }
  return (
    <table className="gm-table" data-testid="gm-history">
      <thead>
        <tr>
          <th>When</th>
          <th>Key</th>
          <th>Change</th>
          <th>Actor</th>
          <th>Source</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((h) => (
          <tr key={h.id}>
            <td title={h.ts}>{new Date(h.ts).toLocaleString()}</td>
            <td className="sk-mono">{h.key}</td>
            <td>
              <span className="gm-muted">{h.old_value ?? '∅'}</span> → {h.new_value ?? '∅'}
            </td>
            <td>{h.actor ?? ''}</td>
            <td>{h.source ?? ''}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

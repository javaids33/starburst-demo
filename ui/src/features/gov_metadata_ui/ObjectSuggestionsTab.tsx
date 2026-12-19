import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { EmptyState, Spinner, errorMessage } from '../../shell/components';
import { GOV_TAGS, qk, useDecideSuggestion } from './api';
import { fmtConfidence, pendingFor, sortByConfidence } from './model';
import type { Items, Suggestion } from './types';

/** Pending suggestions for one object (the gov_tags queue is filtered client side by fqn). */
export function ObjectSuggestionsTab({ fqn }: { fqn: string }) {
  const q = useQuery({
    queryKey: qk.suggestions,
    queryFn: () => api.get<Items<Suggestion>>(`${GOV_TAGS}/suggestions`, { status: 'pending' }),
    retry: false,
  });
  const decide = useDecideSuggestion();
  if (q.isLoading) return <Spinner label="Loading suggestions" />;
  if (q.error) return <div className="gm-error">{errorMessage(q.error)}</div>;
  const rows = sortByConfidence(pendingFor(fqn, q.data?.items ?? []));
  if (rows.length === 0) {
    return <EmptyState title="No pending suggestions" description="Inferred and AI suggestions for this object show up here." />;
  }
  return (
    <table className="gm-table" data-testid="gm-object-suggestions">
      <thead>
        <tr>
          <th>Field</th>
          <th>Suggested</th>
          <th>Source</th>
          <th>Confidence</th>
          <th>Rationale</th>
          <th aria-label="Actions" />
        </tr>
      </thead>
      <tbody>
        {rows.map((s) => (
          <tr key={s.id} data-testid="gm-suggestion">
            <td>{s.field}</td>
            <td className="sk-mono">{s.value}</td>
            <td>{s.source}</td>
            <td>{fmtConfidence(s.confidence)}</td>
            <td>{s.rationale ?? ''}</td>
            <td>
              <button
                type="button"
                className="sk-btn sk-btn-primary"
                disabled={decide.isPending}
                onClick={() => decide.mutate({ id: s.id, verb: 'accept' })}
              >
                Accept
              </button>{' '}
              <button
                type="button"
                className="sk-btn"
                disabled={decide.isPending}
                onClick={() => decide.mutate({ id: s.id, verb: 'reject' })}
              >
                Reject
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

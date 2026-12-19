import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { ConfirmDialog, EmptyState, ErrorState, PageHeader, Spinner, errorMessage, pushToast } from '../../shell/components';
import { GOV_TAGS, invalidateMetadata, qk } from './api';
import { distinctSources, fmtConfidence, sortByConfidence, summarizeDecisions } from './model';
import type { DecisionResult, Items, Suggestion } from './types';

type Verb = 'accept' | 'reject';

/** Pending suggestions across all objects, with bulk accept and reject. */
export default function SuggestionsPage() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: qk.suggestions,
    queryFn: () => api.get<Items<Suggestion>>(`${GOV_TAGS}/suggestions`, { status: 'pending' }),
    retry: false,
  });
  const [source, setSource] = useState('all');
  const [objectFilter, setObjectFilter] = useState('');
  const [picked, setPicked] = useState<Set<number>>(() => new Set());
  const [confirm, setConfirm] = useState<{ verb: Verb; ids: number[] } | null>(null);

  const all = useMemo(() => sortByConfidence(q.data?.items ?? []), [q.data]);
  const sources = useMemo(() => distinctSources(all), [all]);
  const needle = objectFilter.trim().toLowerCase();
  const rows = all.filter((s) => (source === 'all' || s.source === source) && (!needle || s.fqn.includes(needle)));
  const allChecked = rows.length > 0 && rows.every((r) => picked.has(r.id));

  const decide = useMutation({
    mutationFn: async (a: { verb: Verb; ids: number[] }) => {
      const results = await Promise.allSettled(
        a.ids.map((id) => api.post<DecisionResult>(`${GOV_TAGS}/suggestions/${id}/${a.verb}`)),
      );
      return { verb: a.verb, summary: summarizeDecisions(results) };
    },
    onSuccess: ({ verb, summary }) => {
      invalidateMetadata(qc);
      setPicked(new Set());
      setConfirm(null);
      const done = verb === 'accept' ? 'Accepted' : 'Rejected';
      const extras = [
        summary.notApplied ? `${summary.notApplied} not applied (protected manual value)` : '',
        summary.failed ? `${summary.failed} failed` : '',
      ].filter(Boolean);
      pushToast(`${done} ${summary.decided} suggestion(s)${extras.length ? `; ${extras.join('; ')}` : ''}`, summary.failed ? 'warn' : 'success');
    },
    onError: (e) => {
      setConfirm(null);
      pushToast(errorMessage(e), 'error');
    },
  });

  const toggle = (id: number) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const toggleAll = () => setPicked(allChecked ? new Set() : new Set(rows.map((r) => r.id)));
  const selectedIds = [...picked].filter((id) => all.some((s) => s.id === id));

  if (q.isLoading) return <Spinner label="Loading suggestions" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;

  return (
    <div className="gm-page" data-testid="gm-suggestions-page">
      <PageHeader
        title="Suggestions"
        subtitle="Review inferred and AI-generated owner, team and tag suggestions. Manual values are never overwritten."
      />
      <div className="gm-controls">
        <label className="gm-check">
          Source
          <select className="gm-input" aria-label="Source" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="all">All sources</option>
            {sources.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <input
          type="search"
          className="gm-input"
          aria-label="Filter by object"
          placeholder="Filter by fqn…"
          value={objectFilter}
          onChange={(e) => setObjectFilter(e.target.value)}
        />
        <span className="gm-muted">{rows.length} pending</span>
        <div className="gm-actions-inline">
          <button
            type="button"
            className="sk-btn sk-btn-primary"
            disabled={selectedIds.length === 0 || decide.isPending}
            onClick={() => setConfirm({ verb: 'accept', ids: selectedIds })}
          >
            Accept selected ({selectedIds.length})
          </button>{' '}
          <button
            type="button"
            className="sk-btn"
            disabled={selectedIds.length === 0 || decide.isPending}
            onClick={() => decide.mutate({ verb: 'reject', ids: selectedIds })}
          >
            Reject selected
          </button>
        </div>
      </div>

      {rows.length === 0 ? (
        <EmptyState title="No pending suggestions" description="Nothing matches this filter." />
      ) : (
        <table className="gm-table" data-testid="gm-suggestions-table">
          <thead>
            <tr>
              <th>
                <input type="checkbox" aria-label="Select all" checked={allChecked} onChange={toggleAll} />
              </th>
              <th>Object</th>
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
              <tr key={s.id} data-testid="gm-suggestion-row">
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Select ${s.fqn} ${s.field}`}
                    checked={picked.has(s.id)}
                    onChange={() => toggle(s.id)}
                  />
                </td>
                <td className="sk-mono">{s.fqn}</td>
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
                    onClick={() => decide.mutate({ verb: 'accept', ids: [s.id] })}
                  >
                    Accept
                  </button>{' '}
                  <button
                    type="button"
                    className="sk-btn"
                    disabled={decide.isPending}
                    onClick={() => decide.mutate({ verb: 'reject', ids: [s.id] })}
                  >
                    Reject
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <ConfirmDialog
        open={confirm !== null}
        title={`Accept ${confirm?.ids.length ?? 0} suggestion(s)?`}
        body="Each value is applied with the suggestion's source. Manual values are never overwritten."
        confirmText="Accept"
        onConfirm={() => confirm && decide.mutate({ verb: confirm.verb, ids: confirm.ids })}
        onCancel={() => setConfirm(null)}
      />
    </div>
  );
}

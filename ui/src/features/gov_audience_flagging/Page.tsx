import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { api } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, StatusBadge, Tabs, useToast, type Column,
} from '../../shell/components';
import { SCOPES, type Flag, type FlagStatus, type ListResponse, type PolicyItem, type PolicyResponse, type Scope } from './types';

const P = '/gov_audience_flagging';

function FlagInbox() {
  const qc = useQueryClient();
  const toast = useToast();
  const [status, setStatus] = useState<FlagStatus>('open');
  const q = useQuery({
    queryKey: ['gov_audience_flagging', 'flags', status],
    queryFn: () => api.get<ListResponse<Flag>>(`${P}/flags`, { status }),
    refetchInterval: 30_000,
  });
  const act = useMutation({
    mutationFn: ({ id, kind }: { id: number; kind: 'ack' | 'waive' }) => {
      if (kind === 'ack') return api.post(`${P}/flags/${id}/ack`);
      const reason = window.prompt('Waiver reason');
      if (!reason?.trim()) return Promise.reject(new Error('A waiver reason is required'));
      return api.post(`${P}/flags/${id}/waive`, { reason });
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['gov_audience_flagging', 'flags'] }),
    onError: (e: unknown) => toast.error(e instanceof Error ? e.message : String(e)),
  });
  const cols: Column<Flag>[] = [
    { key: 'consumer_label', label: 'Consumer' },
    { key: 'fqn', label: 'Table' },
    { key: 'column_name', label: 'Column', width: 120 },
    { key: 'sensitivity', label: 'Sensitivity', width: 100, render: (v) => <span className="sk-badge" data-tone="danger">{String(v)}</span> },
    { key: 'reason', label: 'Reason' },
    { key: 'status', label: 'Status', width: 110, render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'last_seen', label: 'Last seen', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
    {
      key: 'id', label: '', width: 160,
      render: (_v, r) =>
        r.status === 'open' ? (
          <span style={{ display: 'flex', gap: 6 }}>
            <button type="button" onClick={() => act.mutate({ id: r.id, kind: 'ack' })}>Acknowledge</button>
            <button type="button" onClick={() => act.mutate({ id: r.id, kind: 'waive' })}>Waive</button>
          </span>
        ) : r.waiver_reason ?? '',
    },
  ];
  return (
    <div>
      <div style={{ marginBottom: 8 }}>
        <label>
          Status{' '}
          <select value={status} onChange={(e) => setStatus(e.target.value as FlagStatus)}>
            <option value="open">open</option>
            <option value="acknowledged">acknowledged</option>
            <option value="waived">waived</option>
          </select>
        </label>
      </div>
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {q.data && q.data.items.length === 0 && (
        <EmptyState title="No flags" description="No sensitive data is reaching a broader audience than policy allows." />
      )}
      {q.data && q.data.items.length > 0 && <DataTable columns={cols} rows={q.data.items} csvName="audience-flags" />}
    </div>
  );
}

function PolicyEditor() {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ['gov_audience_flagging', 'policy'], queryFn: () => api.get<PolicyResponse>(`${P}/policy`) });
  const [draft, setDraft] = useState<PolicyItem[]>([]);
  useEffect(() => {
    if (q.data) setDraft(q.data.items);
  }, [q.data]);
  const save = useMutation({
    mutationFn: () => api.put<PolicyResponse>(`${P}/policy`, { items: draft }),
    onSuccess: () => {
      toast.success('Policy saved');
      void qc.invalidateQueries({ queryKey: ['gov_audience_flagging'] });
    },
    onError: (e: unknown) => toast.error(e instanceof Error ? e.message : String(e)),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  return (
    <div>
      <p>
        Widest audience allowed to consume each sensitivity. Consumer registry:{' '}
        <a href="/api/v1/impact_analysis/consumers">consumers</a>, last updated{' '}
        {q.data?.consumers_updated_at ? <RelativeTime value={q.data.consumers_updated_at} /> : 'never'}.
      </p>
      <table>
        <tbody>
          {draft.map((it, i) => (
            <tr key={it.sensitivity}>
              <td>{it.sensitivity}</td>
              <td>
                <select
                  aria-label={`max scope for ${it.sensitivity}`}
                  value={it.max_audience_scope}
                  onChange={(e) => setDraft(draft.map((d, j) => (j === i ? { ...d, max_audience_scope: e.target.value as Scope } : d)))}
                >
                  {SCOPES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" disabled={save.isPending} onClick={() => save.mutate()}>Save policy</button>
    </div>
  );
}

export default function Page() {
  return (
    <div>
      <PageHeader title="Audience exposure" subtitle="Sensitive data read by dashboards and apps with a broader audience than policy allows" />
      <Tabs
        tabs={[
          { id: 'inbox', label: 'Inbox', content: <FlagInbox /> },
          { id: 'policy', label: 'Policy', content: <PolicyEditor /> },
        ]}
      />
    </div>
  );
}

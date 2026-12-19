import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, FilterBar, PageHeader, RelativeTime, Spinner, StatusBadge, fmtDuration, useUrlFilters,
  type Column,
} from '../../shell/components';
import AnomalyDrawer from './AnomalyDrawer';
import { CAUSES, type Anomaly, type AnomalyList } from './types';

const COLUMNS: Column<Anomaly>[] = [
  {
    key: 'direction', label: 'Direction', width: 100,
    render: (v) => <span className="sk-badge" data-tone={v === 'slower' ? 'danger' : 'success'}>{String(v)}</span>,
  },
  { key: 'cause', label: 'Likely cause', width: 150, render: (v) => <span className="sk-badge" data-tone="info">{String(v)}</span> },
  { key: 'ratio', label: 'Ratio', type: 'number', width: 80, render: (v) => `${Number(v).toFixed(1)}x` },
  { key: 'wall_s', label: 'Wall', width: 90, render: (v) => fmtDuration(Number(v)) },
  { key: 'baseline_median', label: 'Baseline', width: 90, render: (v) => fmtDuration(Number(v)) },
  { key: 'severity', label: 'Severity', width: 90, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'user_name', label: 'User', width: 110, render: (v) => (v ? String(v) : '-') },
  { key: 'query_id', label: 'Query' },
  { key: 'detected_at', label: 'Detected', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
];

export default function Page() {
  const [filters, setFilters] = useUrlFilters({ since: '7d', user: '', direction: '', cause: '', status: 'open' });
  const [selected, setSelected] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ['anomalies', 'list', filters],
    // empty filter values must be omitted: the API validates direction/cause as enums and rejects ''
    queryFn: () =>
      api.get<AnomalyList>('/anomalies', {
        ...Object.fromEntries(Object.entries(filters).map(([k, v]) => [k, v === '' ? undefined : v])),
        limit: 500,
      }),
    refetchInterval: 30_000,
  });
  return (
    <div>
      <PageHeader title="Runtime anomalies" subtitle="Queries that ran much slower (or faster) than their own history, with the likely cause" />
      <FilterBar
        value={filters}
        onChange={setFilters}
        fields={[
          {
            key: 'since', label: 'Since', type: 'select',
            options: ['24h', '7d', '30d'].map((s) => ({ value: s, label: s })),
          },
          { key: 'user', label: 'User' },
          {
            key: 'direction', label: 'Direction', type: 'select',
            options: ['slower', 'faster'].map((s) => ({ value: s, label: s })),
          },
          { key: 'cause', label: 'Cause', type: 'select', options: CAUSES.map((c) => ({ value: c, label: c })) },
          {
            key: 'status', label: 'Status', type: 'select',
            options: ['open', 'all'].map((s) => ({ value: s, label: s })),
          },
        ]}
      />
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {q.data && q.data.items.length === 0 && <EmptyState title="No anomalies" description="Nothing unusual in this window." />}
      {q.data && q.data.items.length > 0 && (
        <DataTable columns={COLUMNS} rows={q.data.items} onRowClick={(r) => setSelected(r.query_id)} csvName="anomalies" />
      )}
      <AnomalyDrawer queryId={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

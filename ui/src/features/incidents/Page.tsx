import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, FilterBar, PageHeader, RelativeTime, Spinner, StatusBadge, useUrlFilters,
  type Column,
} from '../../shell/components';
import IncidentDrawer from './IncidentDrawer';
import { KINDS, type Incident, type IncidentList } from './types';

const COLUMNS: Column<Incident>[] = [
  { key: 'severity', label: 'Severity', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'status', label: 'Status', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'kind', label: 'Kind', width: 150, render: (v) => <span className="sk-badge" data-tone="muted">{String(v)}</span> },
  { key: 'title', label: 'Title', width: 440 },
  { key: 'fqn', label: 'Object', width: 320, render: (v) => (v ? String(v) : '-') },
  { key: 'count', label: 'Count', type: 'number', width: 70 },
  { key: 'last_seen_at', label: 'Last seen', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
];

export default function Page() {
  const [filters, setFilters] = useUrlFilters({ status: 'active', kind: '', severity: '', fqn: '', q: '' });
  const [selected, setSelected] = useState<number | null>(null);
  const q = useQuery({
    queryKey: ['incidents', 'list', filters],
    queryFn: () => api.get<IncidentList>('/incidents', { ...filters, limit: 500 }),
    refetchInterval: 15_000,
  });
  return (
    <div>
      <PageHeader title="Incidents" subtitle="Failed writes, failed runs and cluster outages" />
      <FilterBar
        value={filters}
        onChange={setFilters}
        fields={[
          {
            key: 'status', label: 'Status', type: 'select',
            options: ['active', 'open', 'ack', 'resolved'].map((s) => ({ value: s, label: s })),
          },
          { key: 'kind', label: 'Kind', type: 'select', options: KINDS.map((k) => ({ value: k, label: k })) },
          {
            key: 'severity', label: 'Severity', type: 'select',
            options: ['critical', 'warning', 'info'].map((s) => ({ value: s, label: s })),
          },
          { key: 'q', label: 'Search', placeholder: 'title or object contains...' },
          { key: 'fqn', label: 'Object', placeholder: 'catalog, schema or table (contains)' },
        ]}
      />
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {q.data && q.data.items.length === 0 && <EmptyState title="No incidents" description="Nothing matches these filters." />}
      {q.data && q.data.items.length > 0 && (
        <DataTable columns={COLUMNS} rows={q.data.items} onRowClick={(r) => setSelected(r.id)} csvName="incidents" />
      )}
      <IncidentDrawer id={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, StatusBadge, type Column,
} from '../../shell/components';
import {
  STATUS_TONE, type AppDetail, type BoardApp, type ImpactIncident, type ListResponse, type AppWindow,
} from './types';

const P = '/workload_impact';

const INCIDENT_COLUMNS: Column<ImpactIncident>[] = [
  { key: 'severity', label: 'Severity', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'title', label: 'Incident' },
  { key: 'count', label: 'Failures', type: 'number', width: 80 },
  {
    key: 'detail', label: 'Affected',
    render: (_v, r) => {
      const users = (r.detail?.affected_users ?? []).join(', ');
      const tables = (r.detail?.tables ?? []).join(', ');
      return `${users || '-'} / ${tables || '-'}`;
    },
  },
  { key: 'last_seen_at', label: 'Last seen', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
];

function Tile({ app, selected, onSelect }: { app: BoardApp; selected: boolean; onSelect: () => void }) {
  return (
    <button
      type="button"
      className="sk-tile"
      data-status={app.status}
      aria-pressed={selected}
      onClick={onSelect}
      style={{ textAlign: 'left', cursor: 'pointer', borderLeft: `4px solid var(--sk-${STATUS_TONE[app.status]}, currentColor)` }}
    >
      <div className="sk-tile-label">
        {app.app_name} <span className="sk-badge" data-tone="muted">{app.workload_type === 'prod_app' ? 'prod app' : 'dashboard'}</span>
      </div>
      <div className="sk-tile-value">
        <span className="sk-badge" data-tone={STATUS_TONE[app.status]}>{app.status}</span>{' '}
        <small>{app.failures} failed / {app.queries} queries (1h)</small>
      </div>
    </button>
  );
}

function AppPanel({ app }: { app: string }) {
  const q = useQuery({
    queryKey: ['workload_impact', 'app', app],
    queryFn: () => api.get<AppDetail>(`${P}/apps/${encodeURIComponent(app)}`),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const d = q.data;
  if (!d) return null;
  const cols: Column<AppWindow>[] = [
    { key: 'window_start', label: 'Window', width: 120, render: (v) => <RelativeTime value={String(v)} /> },
    { key: 'error_code', label: 'Error' },
    { key: 'failures', label: 'Failures', type: 'number', width: 80 },
    { key: 'users', label: 'Users', render: (v) => (Array.isArray(v) ? v.join(', ') : '') },
  ];
  return (
    <div style={{ marginTop: 16 }}>
      <h3>{d.app_name}: failure windows (24h)</h3>
      <DataTable columns={cols} rows={d.windows} csvName={`workload-${d.app_name}`} />
    </div>
  );
}

export default function Page() {
  const [selected, setSelected] = useState<string | null>(null);
  const board = useQuery({
    queryKey: ['workload_impact', 'board'],
    queryFn: () => api.get<ListResponse<BoardApp>>(`${P}/status-board`),
    refetchInterval: 30_000,
  });
  const incs = useQuery({
    queryKey: ['workload_impact', 'incidents'],
    queryFn: () => api.get<ListResponse<ImpactIncident>>(`${P}/incidents`),
    refetchInterval: 30_000,
  });
  return (
    <div>
      <PageHeader title="Workload health" subtitle="Dashboards and prod apps: status over the last hour and open impact incidents" />
      {board.isLoading && <Spinner />}
      {board.error && <ErrorState error={board.error} onRetry={() => void board.refetch()} />}
      {board.data && board.data.items.length === 0 && (
        <EmptyState title="No dashboard or prod-app traffic" description="Nothing classified as dashboard or prod app ran in the last hour." />
      )}
      {board.data && board.data.items.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 12 }}>
          {board.data.items.map((a) => (
            <Tile key={a.app_name} app={a} selected={selected === a.app_name} onSelect={() => setSelected(a.app_name)} />
          ))}
        </div>
      )}
      {selected && <AppPanel app={selected} />}
      <h3 style={{ marginTop: 24 }}>Open impact incidents</h3>
      {incs.error && <ErrorState error={incs.error} onRetry={() => void incs.refetch()} />}
      {incs.data && incs.data.items.length === 0 && <EmptyState title="No open incidents" />}
      {incs.data && incs.data.items.length > 0 && (
        <DataTable columns={INCIDENT_COLUMNS} rows={incs.data.items} csvName="workload-impact-incidents" />
      )}
    </div>
  );
}

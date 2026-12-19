import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { DataTable, ErrorState, FilterBar, RelativeTime, Spinner, fmtBytes, fmtNumber, type Column, type FilterValue } from '../../shell/components';
import { idleLabel } from './model';
import { RatingBadge } from './shared';
import { RATINGS, type Dataset, type ListResponse } from './types';

type Row = Dataset & Record<string, unknown>;

export const DEFAULT_FILTERS: FilterValue = { rating: '', schema: '', kind: '', origin: '', owner: '', q: '', min_idle_days: '' };

const COLUMNS: Column<Row>[] = [
  { key: 'fqn', label: 'Object', width: 300 },
  { key: 'rating', label: 'Heat', width: 90, render: (v, r) => <RatingBadge rating={v as Dataset['rating']} limited={r.history_limited} /> },
  { key: 'kind', label: 'Kind', width: 70 },
  { key: 'origin', label: 'Origin', width: 90 },
  { key: 'reads_7d', label: 'Reads 7d', type: 'number', width: 90 },
  { key: 'reads_30d', label: '30d', type: 'number', width: 70 },
  { key: 'reads_90d', label: '90d', type: 'number', width: 70 },
  { key: 'users_30d', label: 'Users 30d', type: 'number', width: 90 },
  { key: 'tools_30d', label: 'Tools 30d', type: 'number', width: 90 },
  { key: 'last_read_at', label: 'Last read', type: 'time', width: 100, render: (v, r) => (v ? <RelativeTime value={String(v)} /> : idleLabel(r.idle_days, r.never_read)) },
  { key: 'last_write_at', label: 'Last write', type: 'time', width: 100, render: (v) => (v ? <RelativeTime value={String(v)} /> : '-') },
  { key: 'storage_bytes', label: 'Size', type: 'bytes', width: 90 },
  { key: 'owner', label: 'Owner', width: 120 },
  { key: 'status', label: 'Status', width: 110, render: (v) => (v ? <span className="sk-badge" data-tone={v === 'keep' ? 'success' : 'warn'}>{String(v).replace('_', ' ')}</span> : '') },
];

export function listParams(f: FilterValue): Record<string, string | number> {
  const p: Record<string, string | number> = { limit: 2000, sort: 'reads_30d' };
  for (const k of ['rating', 'schema', 'kind', 'origin', 'owner', 'q'] as const) if (f[k]) p[k] = f[k];
  if (f.min_idle_days !== '' && f.min_idle_days != null && !Number.isNaN(Number(f.min_idle_days))) p.min_idle_days = Number(f.min_idle_days);
  return p;
}

export default function Datasets({ filters, onFilters, onOpen }: { filters: FilterValue; onFilters: (f: FilterValue) => void; onOpen: (fqn: string) => void }) {
  const q = useQuery({
    queryKey: ['dataset_heat', 'datasets', filters],
    queryFn: () => api.get<ListResponse>('/dataset_heat/datasets', listParams(filters)),
  });
  return (
    <div>
      <FilterBar
        value={filters}
        onChange={onFilters}
        fields={[
          { key: 'rating', label: 'Heat', type: 'select', options: RATINGS.map((r) => ({ value: r, label: r })) },
          { key: 'schema', label: 'Schema', placeholder: 'e.g. finance_mart' },
          { key: 'kind', label: 'Kind', type: 'select', options: ['table', 'view', 'mv'].map((k) => ({ value: k, label: k })) },
          { key: 'origin', label: 'Origin', type: 'select', options: ['native', 'dbt', 'mv', 'federated'].map((k) => ({ value: k, label: k })) },
          { key: 'owner', label: 'Owner or team', placeholder: 'name' },
          { key: 'q', label: 'Name contains', placeholder: 'text' },
          { key: 'min_idle_days', label: 'Days since last read >=', placeholder: 'X' },
        ]}
      />
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {q.data && (
        <>
          <p className="sk-muted" style={{ margin: '0 0 6px' }}>
            {fmtNumber(q.data.total)} objects match; usage history {Math.round(q.data.history_days)} days. A * marks never-read objects the history cannot yet prove dormant. Total {fmtBytes(q.data.items.reduce((s, r) => s + (r.storage_bytes ?? 0), 0))}.
          </p>
          <DataTable columns={COLUMNS} rows={q.data.items as Row[]} height={560} csvName="dataset-heat" onRowClick={(r) => onOpen(r.fqn)} emptyText="No objects match these filters" />
        </>
      )}
    </div>
  );
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  DataTable,
  ErrorState,
  FilterBar,
  PageHeader,
  RelativeTime,
  Spinner,
  pushToast,
  useUrlFilters,
  type Column,
  type Row,
} from '../../shell/components';
import { ageTone, type FreshnessItem } from './lib';

const STALE = [
  { value: '60', label: '> 1h' },
  { value: '1440', label: '> 24h' },
  { value: '4320', label: '> 72h' },
];

interface Settings {
  stamp_comments: boolean;
  stamp_schemas: string[];
}

function SettingsPanel() {
  const qc = useQueryClient();
  const { data, error } = useQuery({
    queryKey: ['freshness', 'settings'],
    queryFn: () => api.get<Settings>('/freshness/settings'),
    retry: false,
  });
  const save = useMutation({
    mutationFn: (s: Partial<Settings>) => api.put<Settings>('/freshness/settings', s),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['freshness', 'settings'] }),
    onError: (e: Error) => pushToast(e.message, 'error'),
  });
  if (error || !data) return null; // admin only
  return (
    <details className="sk-card" style={{ margin: '8px 0' }}>
      <summary>Settings</summary>
      <label style={{ display: 'block', margin: '6px 0' }}>
        <input
          type="checkbox"
          checked={data.stamp_comments}
          onChange={(e) => save.mutate({ stamp_comments: e.target.checked })}
        />{' '}
        Stamp last-refreshed into table comments (at most hourly per table)
      </label>
      <label>
        Schemas (comma separated, catalog.schema or schema){' '}
        <input
          className="sk-input"
          defaultValue={data.stamp_schemas.join(', ')}
          onBlur={(e) => save.mutate({ stamp_schemas: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })}
        />
      </label>
    </details>
  );
}

export default function Page() {
  const [f, setF] = useUrlFilters({ catalog: '', schema: '', stale_minutes: '' });
  const qc = useQueryClient();
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['freshness', 'list', f],
    queryFn: () =>
      api.get<{ items: FreshnessItem[]; total: number }>('/freshness', {
        catalog: f.catalog || undefined,
        schema: f.schema || undefined,
        stale_minutes: f.stale_minutes || undefined,
      }),
    refetchInterval: 30_000,
  });
  const refresh = useMutation({
    mutationFn: () => api.post('/freshness/refresh'),
    onSuccess: () => {
      pushToast('Scan complete', 'success');
      qc.invalidateQueries({ queryKey: ['freshness'] });
    },
    onError: (e: Error) => pushToast(e.message, 'error'),
  });
  const columns: Column[] = [
    { key: 'fqn', label: 'Table', width: 320 },
    { key: 'kind', label: 'Kind', width: 70 },
    {
      key: 'last_data_change_at',
      label: 'Last refreshed',
      type: 'time',
      width: 140,
      render: (v, r) => (
        <span className="sk-badge" data-tone={ageTone((r as unknown as FreshnessItem).age_minutes)}>
          {v ? <RelativeTime value={v as string} /> : 'never'}
        </span>
      ),
    },
    { key: 'last_writer', label: 'Writer', width: 110 },
    { key: 'last_query_id', label: 'Query', width: 220 },
    { key: 'source', label: 'Source', width: 80 },
  ];
  return (
    <div>
      <PageHeader
        title="Freshness"
        subtitle="When did each table, view and materialized view last receive data?"
        actions={
          <button className="sk-btn" disabled={refresh.isPending} onClick={() => refresh.mutate()}>
            {refresh.isPending ? 'Scanning...' : 'Scan now'}
          </button>
        }
      />
      <FilterBar
        fields={[
          { key: 'catalog', label: 'Catalog', placeholder: 'iceberg' },
          { key: 'schema', label: 'Schema' },
          { key: 'stale_minutes', label: 'Stale', type: 'select', options: STALE },
        ]}
        value={f}
        onChange={(v) => setF(v as typeof f)}
      />
      <SettingsPanel />
      {isLoading && <Spinner />}
      {error && <ErrorState error={error} onRetry={() => refetch()} />}
      {data && (
        <DataTable
          columns={columns}
          rows={data.items as unknown as Row[]}
          csvName="freshness"
          emptyText="No tables tracked yet"
        />
      )}
    </div>
  );
}

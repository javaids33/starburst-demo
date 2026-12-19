import { useNavigate } from 'react-router-dom';
import { useMemo, useState } from 'react';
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
import { PAGE_SIZE, ageTone, slaTone, staleParam, tableHref, type FreshnessItem, type SlaStatus } from './lib';

const STALE = [
  { value: 'all', label: 'All tables' },
  { value: '60', label: '> 1h' },
  { value: '1440', label: '> 24h' },
  { value: '4320', label: '> 72h' },
];

interface Settings {
  stamp_comments: boolean;
  stamp_schemas: string[];
}

function SettingsPanel({ isAdmin }: { isAdmin: boolean }) {
  const qc = useQueryClient();
  const { data, error } = useQuery({
    queryKey: ['freshness', 'settings'],
    queryFn: () => api.get<Settings>('/freshness/settings'),
    retry: false,
    enabled: isAdmin,
  });
  const save = useMutation({
    mutationFn: (s: Partial<Settings>) => api.put<Settings>('/freshness/settings', s),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['freshness', 'settings'] }),
    onError: (e: Error) => pushToast(e.message, 'error'),
  });
  if (!isAdmin || error || !data) return null; // admin only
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
  const [f, setF] = useUrlFilters({ catalog: '', schema: '', q: '', stale_minutes: '1440', internal: '', mine: '', team: '' });
  const qc = useQueryClient();
  const navigate = useNavigate();
  const me = useQuery({
    queryKey: ['freshness', 'me'],
    queryFn: () => api.get<{ user?: string; is_admin?: boolean }>('/auth/me'),
    retry: false,
    staleTime: 300_000,
  });
  const isAdmin = !!me.data?.is_admin;
  const sla = useQuery({
    queryKey: ['freshness', 'sla-status'],
    queryFn: () => api.get<{ items: SlaStatus[] }>('/freshness_sla/status'),
    retry: false,
    refetchInterval: 30_000,
  });
  const slaByFqn = useMemo(() => new Map((sla.data?.items ?? []).map((s) => [s.fqn, s])), [sla.data]);
  const [page, setPage] = useState(0);
  const teams = useQuery({
    queryKey: ['freshness', 'teams'],
    queryFn: () => api.get<{ items: string[] }>('/freshness/teams'),
    retry: false,
    staleTime: 300_000,
  });
  const user = me.data?.user;
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['freshness', 'list', f, page, user],
    queryFn: () =>
      api.get<{ items: FreshnessItem[]; total: number }>('/freshness', {
        catalog: f.catalog || undefined,
        schema: f.schema || undefined,
        q: f.q || undefined,
        include_internal: f.internal === 'show' ? true : undefined,
        stale_minutes: staleParam(f.stale_minutes),
        sort: 'overdue',
        team: f.team || undefined,
        owner: f.mine === 'mine' && user ? user : undefined,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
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
    {
      key: 'sla_state',
      label: 'SLA',
      width: 90,
      render: (_v, r) => {
        const s = slaByFqn.get((r as unknown as FreshnessItem).fqn);
        return s ? (
          <span className="sk-badge" data-tone={slaTone(s.state) ?? 'muted'}>
            {s.state}
          </span>
        ) : (
          <span className="sk-badge" data-tone="muted">
            none
          </span>
        );
      },
    },
    { key: 'sla_due', label: 'Due at', type: 'time', width: 140 },
    { key: 'owner', label: 'Owner', width: 110 },
    { key: 'team', label: 'Team', width: 110 },
    { key: 'last_writer', label: 'Writer', width: 110 },
    { key: 'last_query_id', label: 'Query', width: 220 },
    { key: 'source', label: 'Source', width: 80 },
  ];
  const rows = (data?.items ?? []).map((i) => {
    const s = slaByFqn.get(i.fqn);
    return { ...i, sla_due: s?.due_at ?? null, owner: i.owner ?? s?.owner ?? null };
  });
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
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
          { key: 'q', label: 'Search', placeholder: 'table name' },
          { key: 'mine', label: 'Owner', type: 'select', options: [{ value: 'mine', label: 'My tables' }] },
          { key: 'internal', label: 'Backing tables', type: 'select', options: [{ value: 'show', label: 'Show (__vN)' }] },
          { key: 'stale_minutes', label: 'Stale', type: 'select', options: STALE },
          {
            key: 'team',
            label: 'Team',
            type: 'select',
            options: (teams.data?.items ?? []).map((t) => ({ value: t, label: t })),
          },
        ]}
        value={f}
        onChange={(v) => {
          setPage(0);
          setF(v as typeof f);
        }}
      />
      <SettingsPanel isAdmin={isAdmin} />
      {isLoading && <Spinner />}
      {error && <ErrorState error={error} onRetry={() => refetch()} />}
      {data && (
        <DataTable
          columns={columns}
          rows={rows as unknown as Row[]}
          height={Math.max(360, (typeof window === 'undefined' ? 900 : window.innerHeight) - 300)}
          onRowClick={(r) => navigate(tableHref(r as unknown as FreshnessItem))}
          csvName="freshness"
          emptyText="No tables match these filters"
        />
      )}
      {data && total > PAGE_SIZE && (
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '6px 0' }}>
          <button className="sk-btn" disabled={page === 0} onClick={() => setPage(page - 1)}>
            Prev
          </button>
          <span>
            Page {page + 1} of {pages} ({total} tables, most overdue first)
          </span>
          <button className="sk-btn" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
            Next
          </button>
        </div>
      )}
    </div>
  );
}

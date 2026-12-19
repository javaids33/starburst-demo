import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQueries } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, StatusBadge, type Column } from '../../shell/components';
import { freshnessOf, mvFqn, mvHref, REFRESH_MODE_LABEL, type Freshness, type Mv, type Staleness } from './lib';
import { useMvs } from './api';

/** Staleness is checked for the first rows only, to keep the list to a bounded number of requests. */
const FRESHNESS_LIMIT = 200;

export type MvRow = {
  id: number;
  fqn: string;
  owner: string;
  team: string;
  mode: string;
  live: number | null;
  freshness: Freshness;
  updated_at: string;
};

export function MvList() {
  const list = useMvs();
  const [q, setQ] = useState('');
  const mvs: Mv[] = useMemo(() => list.data?.items ?? [], [list.data]);
  const checked = mvs.slice(0, FRESHNESS_LIMIT);
  const stale = useQueries({
    queries: checked.map((m) => ({
      queryKey: ['managed_mv', 'staleness', m.id],
      queryFn: () => api.get<Staleness>(`/managed_mv/mvs/${m.id}/staleness`),
      retry: false,
      staleTime: 30_000,
    })),
  });

  const rows = useMemo<MvRow[]>(() => {
    const byId = new Map<number, Staleness | undefined>();
    checked.forEach((m, i) => byId.set(m.id, stale[i]?.data));
    return mvs.map((m) => ({
      id: m.id,
      fqn: mvFqn(m),
      owner: m.owner ?? '',
      team: m.team ?? '',
      mode: REFRESH_MODE_LABEL[m.refresh_mode] ?? m.refresh_mode,
      live: m.live_version,
      freshness: byId.has(m.id) ? freshnessOf(byId.get(m.id)) : 'UNKNOWN',
      updated_at: m.updated_at,
    }));
    // stale is a fresh array each render; depend on its data signature instead
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mvs, stale.map((s) => s.dataUpdatedAt).join(',')]);

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return needle ? rows.filter((r) => r.fqn.includes(needle) || r.owner.toLowerCase().includes(needle) || r.team.toLowerCase().includes(needle)) : rows;
  }, [rows, q]);

  const columns: Column<MvRow>[] = [
    {
      key: 'fqn',
      label: 'Materialized view',
      render: (v, r) => <Link to={mvHref(r.id)}>{String(v)}</Link>,
    },
    { key: 'freshness', label: 'Freshness', render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'mode', label: 'Refresh mode' },
    { key: 'live', label: 'Live version', type: 'number' },
    { key: 'owner', label: 'Created by' },
    { key: 'team', label: 'Team' },
    { key: 'updated_at', label: 'Updated', type: 'time', render: (v) => <RelativeTime value={String(v)} /> },
  ];

  return (
    <div>
      <PageHeader
        title="Materialized views"
        subtitle="Managed MVs: versioned CTAS with a view swap. Create one from the SQL editor with Save as MV."
        actions={
          <input
            className="sk-input"
            aria-label="Filter materialized views"
            placeholder="Filter by name, owner or team"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        }
      />
      {list.isLoading && <Spinner label="Loading materialized views" />}
      {list.error && <ErrorState error={list.error} onRetry={() => void list.refetch()} />}
      {list.data && mvs.length === 0 && (
        <EmptyState title="No materialized views yet" description="Write a SELECT in the query editor and choose Save as MV." />
      )}
      {list.data && mvs.length > 0 && (
        <DataTable<MvRow> columns={columns} rows={filtered} csvName="managed-mvs" emptyText="No matches" />
      )}
    </div>
  );
}

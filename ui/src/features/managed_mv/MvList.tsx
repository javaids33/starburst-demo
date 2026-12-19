import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQueries } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, StatusBadge, type Column } from '../../shell/components';
import { TrustBadge, NextRefresh } from './TrustBadge';
import { freshnessOf, mvFqn, mvHref, refreshDuration, verdictRank, type Freshness, type Mv, type Staleness, type Trust } from './lib';
import { useMvs } from './api';

/** Staleness is checked for the first rows only, to keep the list to a bounded number of requests. */
const FRESHNESS_LIMIT = 200;

export type MvRow = {
  id: number;
  fqn: string;
  owner: string;
  team: string;
  cron: string;
  last_state: string;
  last_error: string;
  last_duration_s: number | null;
  live: number | null;
  freshness: Freshness;
  trust?: Trust;
  trust_verdict: string;
  next_refresh_at: string;
  last_refreshed_at: string;
  updated_at: string;
};

export function MvList() {
  const list = useMvs();
  const [q, setQ] = useState('');
  const mvs: Mv[] = useMemo(() => list.data?.items ?? [], [list.data]);
  // MVs that carry a server-computed trust block do not need a separate staleness request
  const checked = mvs.slice(0, FRESHNESS_LIMIT).filter((m) => !m.trust);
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
      cron: m.trust?.next_refresh_source?.cron ?? '',
      last_state: m.last_refresh?.state ?? m.trust?.last_refresh_state ?? '',
      last_error: m.last_refresh?.state === 'failed' ? (m.last_refresh.error ?? '') : '',
      last_duration_s: refreshDuration(m.last_refresh),
      live: m.live_version,
      freshness: m.trust
        ? m.trust.sources_changed == null ? 'UNKNOWN' : m.trust.sources_changed ? 'STALE' : 'FRESH'
        : byId.has(m.id) ? freshnessOf(byId.get(m.id)) : 'UNKNOWN',
      trust: m.trust,
      trust_verdict: m.trust?.verdict ?? '',
      next_refresh_at: m.trust?.next_refresh_at ?? '',
      last_refreshed_at: m.trust?.last_refreshed_at ?? '',
      updated_at: m.updated_at,
    }));
    // stale is a fresh array each render; depend on its data signature instead
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mvs, stale.map((s) => s.dataUpdatedAt).join(',')]);

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const hit = needle ? rows.filter((r) => r.fqn.includes(needle) || r.owner.toLowerCase().includes(needle) || r.team.toLowerCase().includes(needle)) : rows;
    // default order: failing, then stale, then the rest (stable, so name order is kept within a group)
    return hit.slice().sort((a, b) => verdictRank(a.trust_verdict) - verdictRank(b.trust_verdict));
  }, [rows, q]);

  const columns: Column<MvRow>[] = [
    {
      key: 'fqn',
      label: 'Materialized view',
      width: 360,
      render: (v, r) => <Link to={mvHref(r.id)} title={String(v)}>{String(v)}</Link>,
    },
    { key: 'trust_verdict', label: 'Trust', width: 130, render: (_v, r) => <TrustBadge trust={r.trust} /> },
    { key: 'last_refreshed_at', label: 'Last refreshed', type: 'time', render: (v) => (v ? <RelativeTime value={String(v)} /> : <span className="sk-muted">never</span>) },
    { key: 'next_refresh_at', label: 'Next refresh', type: 'time', render: (_v, r) => <NextRefresh trust={r.trust} /> },
    { key: 'freshness', label: 'Sources', render: (v) => <StatusBadge state={String(v)} /> },
    {
      key: 'cron',
      label: 'Schedule',
      width: 130,
      render: (v, r) => (v ? <code title={r.trust?.next_refresh_source ? `${r.trust.next_refresh_source.cron} ${r.trust.next_refresh_source.timezone}` : undefined}>{String(v)}</code> : <span className="sk-muted">manual</span>),
    },
    {
      key: 'last_state',
      label: 'Last status',
      width: 200,
      render: (v, r) =>
        v ? (
          <span title={r.last_error || undefined}>
            <StatusBadge state={String(v).toUpperCase()} />
            {r.last_error && <span className="sk-muted" style={{ marginLeft: 6 }}>{r.last_error.slice(0, 40)}</span>}
          </span>
        ) : (
          <span className="sk-muted">never</span>
        ),
    },
    { key: 'last_duration_s', label: 'Duration', type: 'duration', width: 90 },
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
        <DataTable<MvRow> columns={columns} rows={filtered} height={640} csvName="managed-mvs" emptyText="No matches" />
      )}
    </div>
  );
}

import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../shell/api';
import type { PublicSettings } from '../../shell/types';
import {
  ConfirmDialog,
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  Spinner,
  StatTile,
  StatusBadge,
  TimeSeriesChart,
  errorMessage,
  fmtBytes,
  fmtDuration,
  fmtNumber,
  pushToast,
  relativeTime,
  type Column,
} from '../../shell/components';
import {
  RANGES,
  chartRows,
  killErrorMessage,
  parseTrinoTs,
  sqlPreview,
  trinoUiHref,
  type History,
  type LiveList,
  type LiveQuery,
  type Summary,
} from './model';

const BASE_KEY = ['cluster_overview'] as const;
const SUMMARY_MS = 15_000;
const LIVE_MS = 5_000;

const NODE_COLUMNS: Column<Record<string, unknown>>[] = [
  { key: 'node_id', label: 'Node', width: 260 },
  { key: 'http_uri', label: 'URI' },
  { key: 'node_version', label: 'Version', width: 90 },
  {
    key: 'coordinator',
    label: 'Role',
    width: 110,
    render: (v) => (v ? 'coordinator' : 'worker'),
  },
  { key: 'state', label: 'State', width: 110, render: (v) => <StatusBadge state={String(v ?? '')} /> },
];

export default function ClusterOverviewPage() {
  const qc = useQueryClient();
  const [minutes, setMinutes] = useState<number>(RANGES[1].minutes);
  const [target, setTarget] = useState<LiveQuery | null>(null);

  const summary = useQuery({
    queryKey: [...BASE_KEY, 'summary'],
    queryFn: () => api.get<Summary>('/cluster_overview/summary'),
    refetchInterval: SUMMARY_MS,
    retry: false,
  });
  const history = useQuery({
    queryKey: [...BASE_KEY, 'history', minutes],
    queryFn: () => api.get<History>('/cluster_overview/history', { minutes }),
    refetchInterval: SUMMARY_MS,
    retry: false,
  });
  const live = useQuery({
    queryKey: [...BASE_KEY, 'live'],
    queryFn: () => api.get<LiveList>('/cluster_overview/queries/live'),
    refetchInterval: LIVE_MS,
    retry: false,
  });
  const settings = useQuery({
    queryKey: ['shell', 'settings', 'public'],
    queryFn: () => api.get<PublicSettings>('/settings/public'),
    staleTime: 300_000,
    retry: false,
  });

  const kill = useMutation({
    mutationFn: (id: string) => api.post(`/cluster_overview/queries/${encodeURIComponent(id)}/kill`),
    onSuccess: (_data, id) => {
      pushToast(`Killed ${id}`, 'success');
      void qc.invalidateQueries({ queryKey: [...BASE_KEY, 'live'] });
    },
    onError: (e, id) => {
      const status = e instanceof ApiError ? e.status : 0;
      pushToast(`${id}: ${killErrorMessage(status, errorMessage(e))}`, 'error');
      void qc.invalidateQueries({ queryKey: [...BASE_KEY, 'live'] });
    },
    onSettled: () => setTarget(null),
  });

  const s = summary.data;
  const trinoHref = trinoUiHref(settings.data?.public_trino_url);
  const chart = useMemo(() => chartRows(history.data?.items ?? []), [history.data]);
  const liveRows = useMemo(
    () =>
      (live.data?.items ?? []).map((q) => ({
        ...q,
        query_text: sqlPreview(q.query, 140),
        queued_s: q.queued_time_ms == null ? null : q.queued_time_ms / 1000,
        started_at: relativeTime(parseTrinoTs(q.started ?? q.created)),
        _action: q.query_id,
      })),
    [live.data],
  );

  const liveColumns = useMemo<Column<Record<string, unknown>>[]>(
    () => [
      {
        key: 'query_id',
        label: 'Query',
        width: 250,
        render: (v) => (
          <Link to={`/insights/queries/${encodeURIComponent(String(v))}`} style={{ fontFamily: 'var(--font-mono)' }}>
            {String(v)}
          </Link>
        ),
      },
      { key: 'state', label: 'State', width: 120, render: (v) => <StatusBadge state={String(v ?? '')} /> },
      { key: 'user', label: 'User', width: 120 },
      { key: 'source', label: 'Source', width: 160 },
      { key: 'queued_s', label: 'Queued', type: 'duration', width: 90 },
      { key: 'started_at', label: 'Started', width: 100 },
      { key: 'query_text', label: 'SQL', width: 420 },
      {
        key: '_action',
        label: '',
        width: 90,
        render: (_v, row) => (
          <button
            type="button"
            className="sk-btn sk-btn-danger"
            aria-label={`Kill query ${String(row.query_id)}`}
            onClick={() => setTarget(row as unknown as LiveQuery)}
          >
            Kill
          </button>
        ),
      } as Column<Record<string, unknown>>,
    ],
    [],
  );

  return (
    <div className="sk-page co-page">
      <PageHeader
        title="Cluster"
        subtitle={
          s
            ? `Trino ${s.version ?? '-'} \u00b7 ${s.environment ?? '-'} \u00b7 ${s.active_nodes} active node${s.active_nodes === 1 ? '' : 's'}`
            : 'Version, nodes, live queries and sampled history'
        }
        actions={
          trinoHref ? (
            <a className="sk-btn" href={trinoHref} target="_blank" rel="noreferrer">
              Open in Trino UI
            </a>
          ) : undefined
        }
      />

      {summary.isPending && <Spinner label="Loading cluster summary" />}
      {summary.isError && <ErrorState error={summary.error} onRetry={() => void summary.refetch()} />}

      {s && (
        <div className="co-tiles" style={{ display: 'grid', gap: 8, gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))' }}>
          <StatTile label="Version" value={s.version ?? '-'} />
          <StatTile label="Uptime" value={fmtDuration(s.uptime)} />
          <StatTile label="Active nodes" value={fmtNumber(s.active_nodes)} />
          <StatTile label="Running" value={fmtNumber(s.running)} />
          <StatTile label="Queued" value={fmtNumber(s.queued)} />
          <StatTile label="Blocked" value={fmtNumber(s.blocked)} />
          <StatTile
            label="Heap used / max"
            value={`${fmtBytes(s.heap_used_bytes)} / ${fmtBytes(s.heap_max_bytes)}`}
          />
        </div>
      )}

      <section className="co-section" style={{ marginTop: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <h2 style={{ fontSize: 14, margin: '8px 0' }}>History</h2>
          <div role="group" aria-label="History range" style={{ display: 'flex', gap: 4 }}>
            {RANGES.map((r) => (
              <button
                key={r.minutes}
                type="button"
                className={r.minutes === minutes ? 'sk-btn sk-btn-primary' : 'sk-btn'}
                aria-pressed={r.minutes === minutes}
                onClick={() => setMinutes(r.minutes)}
              >
                {r.label}
              </button>
            ))}
          </div>
        </div>
        {history.isPending && <Spinner label="Loading history" />}
        {history.isError && <ErrorState error={history.error} onRetry={() => void history.refetch()} />}
        {history.data && history.data.items.length === 0 && (
          <EmptyState title="No samples yet" description="The sampler records one point every 15 seconds." />
        )}
        {chart.length > 0 && (
          <div style={{ display: 'grid', gap: 16, gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))' }}>
            <div>
              <h3 style={{ fontSize: 12, color: 'var(--text-muted)' }}>Running and queued</h3>
              <TimeSeriesChart
                data={chart as unknown as Record<string, unknown>[]}
                x="t"
                kind="line"
                height={220}
                series={[
                  { key: 'running', label: 'Running' },
                  { key: 'queued', label: 'Queued' },
                ]}
              />
            </div>
            <div>
              <h3 style={{ fontSize: 12, color: 'var(--text-muted)' }}>Heap</h3>
              <TimeSeriesChart
                data={chart as unknown as Record<string, unknown>[]}
                x="t"
                kind="area"
                height={220}
                yFormat={(n) => fmtBytes(n)}
                series={[
                  { key: 'heap_used', label: 'Heap used' },
                  { key: 'heap_max', label: 'Heap max' },
                ]}
              />
            </div>
          </div>
        )}
      </section>

      <section className="co-section" style={{ marginTop: 16 }}>
        <h2 style={{ fontSize: 14, margin: '8px 0' }}>Nodes</h2>
        <DataTable
          columns={NODE_COLUMNS as Column[]}
          rows={(s?.nodes ?? []) as unknown as Record<string, unknown>[]}
          height={180}
          csvName="cluster-nodes"
          emptyText="No nodes reported"
        />
      </section>

      <section className="co-section" style={{ marginTop: 16 }}>
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 8 }}>
          <h2 style={{ fontSize: 14, margin: '8px 0' }}>Live queries</h2>
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {live.data ? `${live.data.total} running or queued \u00b7 refreshes every 5s` : ''}
          </span>
        </div>
        {live.isPending && <Spinner label="Loading live queries" />}
        {live.isError && <ErrorState error={live.error} onRetry={() => void live.refetch()} />}
        {live.data && (
          <DataTable
            columns={liveColumns}
            rows={liveRows as unknown as Record<string, unknown>[]}
            height={360}
            csvName="live-queries"
            emptyText="No queries are running right now"
          />
        )}
      </section>

      <ConfirmDialog
        open={target != null}
        danger
        title="Kill this query?"
        body={
          target ? (
            <div>
              <p>
                <code style={{ fontFamily: 'var(--font-mono)' }}>{target.query_id}</code> by {target.user ?? 'unknown'} will
                be cancelled in Trino with the message &ldquo;killed from Trino Console&rdquo;.
              </p>
              <p style={{ color: 'var(--text-muted)' }}>{sqlPreview(target.query, 200)}</p>
            </div>
          ) : null
        }
        confirmText="Kill query"
        onConfirm={() => target && kill.mutate(target.query_id)}
        onCancel={() => setTarget(null)}
      />
    </div>
  );
}

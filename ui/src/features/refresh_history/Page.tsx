import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, FilterBar, PageHeader, RelativeTime, Spinner, Sparkline, StatusBadge, useUrlFilters,
  fmtDuration,
  type Column,
} from '../../shell/components';
import type { HistoryJob, HistoryRun, Listing } from './types';

const JOB_COLUMNS: Column<HistoryJob>[] = [
  { key: 'last_status', label: 'Status', width: 110, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'name', label: 'Name', width: 380 },
  { key: 'kind', label: 'Kind', width: 90, render: (v) => <span className="sk-badge" data-tone="muted">{String(v)}</span> },
  {
    key: 'recent_durations', label: 'Duration trend', width: 120,
    render: (v) => <Sparkline values={(v as number[]) ?? []} width={100} />,
  },
  { key: 'p50_duration_s', label: 'p50', type: 'duration', width: 80 },
  { key: 'p95_duration_s', label: 'p95', type: 'duration', width: 80 },
  {
    key: 'success_rate_7d', label: 'Success 7d', width: 90,
    render: (v) => (v == null ? '-' : `${Math.round(Number(v) * 100)}%`),
  },
  { key: 'consecutive_failures', label: 'Fail streak', type: 'number', width: 90 },
  { key: 'last_success_at', label: 'Last success', width: 110, render: (v) => (v ? <RelativeTime value={String(v)} /> : '-') },
  { key: 'next_run', label: 'Next run', width: 110, render: (v) => (v ? <RelativeTime value={String(v)} /> : '-') },
];

const RUN_COLUMNS: Column<HistoryRun>[] = [
  { key: 'status', label: 'Status', width: 110, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'started_at', label: 'Started', width: 110, render: (v) => (v ? <RelativeTime value={String(v)} /> : '-') },
  { key: 'duration_s', label: 'Duration', type: 'duration', width: 90 },
  { key: 'trigger', label: 'Trigger', width: 90, render: (v) => (v ? String(v) : '-') },
  { key: 'rows_written', label: 'Rows', type: 'number', width: 90 },
  { key: 'error', label: 'Error', render: (v) => (v ? <span title={String(v)}>{String(v).slice(0, 120)}</span> : '') },
  {
    key: 'query_ids', label: 'Queries', width: 160,
    render: (v) => (
      <span>
        {((v as string[]) ?? []).slice(0, 3).map((q) => (
          <Link key={q} to={`/insights/queries/${q}`} onClick={(e) => e.stopPropagation()} style={{ marginRight: 6 }}>
            {q.slice(-10)}
          </Link>
        ))}
      </span>
    ),
  },
];

function Runs({ job, failedOnly }: { job: HistoryJob; failedOnly: boolean }) {
  const q = useQuery({
    queryKey: ['refresh_history', 'runs', job.kind, job.name, failedOnly],
    queryFn: () =>
      api.get<Listing<HistoryRun>>('/refresh_history/runs', {
        target: job.name, since: '30d', ...(failedOnly ? { status: 'failed' } : {}), limit: 200,
      }),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const rows = (q.data?.items ?? []).filter((r) => r.kind === job.kind && r.name === job.name);
  return (
    <div>
      <h3 style={{ margin: '16px 0 8px' }}>
        Runs of {job.name} ({fmtDuration(job.p50_duration_s ?? 0)} median)
      </h3>
      {rows.length === 0 ? <EmptyState title="No runs" description="No runs in the last 30 days." /> : (
        <DataTable columns={RUN_COLUMNS} rows={rows} csvName={`runs-${job.name}`} />
      )}
    </div>
  );
}

export default function Page() {
  const [filters, setFilters] = useUrlFilters({ name: '', failed: '' });
  const [selected, setSelected] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ['refresh_history', 'jobs'],
    queryFn: () => api.get<Listing<HistoryJob>>('/refresh_history/jobs'),
    refetchInterval: 30_000,
  });
  const failedOnly = filters.failed === '1';
  const items = (q.data?.items ?? []).filter(
    (j) =>
      (!filters.name || j.name.toLowerCase().includes(filters.name.toLowerCase())) &&
      (!failedOnly || j.last_status === 'failed' || j.consecutive_failures > 0),
  );
  const job = items.find((j) => `${j.kind}:${j.name}` === selected) ?? null;
  return (
    <div>
      <PageHeader title="Refresh history" subtitle="Scheduled jobs, materialized view refreshes, DAGs and external scheduled queries" />
      <FilterBar
        value={filters}
        onChange={setFilters}
        fields={[
          { key: 'name', label: 'Name', placeholder: 'job or table' },
          { key: 'failed', label: 'Status', type: 'select', options: [{ value: '1', label: 'Failed only' }] },
        ]}
      />
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {q.data && items.length === 0 && (
        <EmptyState title="No runs found" description="No scheduled or refresh runs match these filters." />
      )}
      {items.length > 0 && (
        <DataTable columns={JOB_COLUMNS} rows={items} onRowClick={(r) => setSelected(`${r.kind}:${r.name}`)} csvName="refresh-jobs" />
      )}
      {job && <Runs job={job} failedOnly={failedOnly} />}
    </div>
  );
}

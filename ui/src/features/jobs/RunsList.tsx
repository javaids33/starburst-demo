import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { DataTable, ErrorState, FilterBar, PageHeader, Spinner, StatusBadge, EmptyState, type Column } from '../../shell/components';
import { BASE } from './shared';
import { runIdOf, useRuns, type Run } from './api';

const STATE_OPTIONS = ['queued', 'running', 'succeeded', 'failed', 'cancelled'].map((s) => ({ value: s, label: s }));

/** Runs for all jobs, or only one job when jobId is given (embedded in the job detail). */
export function RunsList({ jobId, embedded = false }: { jobId?: string; embedded?: boolean }) {
  const nav = useNavigate();
  const [filters, setFilters] = useState<{ state: string }>({ state: '' });
  const runs = useRuns({ job_id: jobId, state: filters.state });

  const columns: Column<Run>[] = [
    { key: 'run_id', label: 'Run', width: 110, render: (v) => <span className="sk-mono">{String(v ?? '').slice(0, 8)}</span> },
    { key: 'job_name', label: 'Job', width: 200 },
    { key: 'version', label: 'Version', type: 'number', width: 80 },
    { key: 'trigger', label: 'Trigger', width: 90 },
    { key: 'state', label: 'State', width: 110, render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'attempt', label: 'Attempt', type: 'number', width: 80 },
    { key: 'queued_at', label: 'Queued', type: 'time', width: 160 },
    { key: 'duration_s', label: 'Duration', type: 'duration', width: 100 },
    { key: 'error', label: 'Error', width: 260 },
  ];

  return (
    <>
      {!embedded && <PageHeader title="Job runs" subtitle="Every run of every job, newest first. Refreshes every 5 seconds." actions={<button type="button" className="sk-btn" onClick={() => nav(BASE)}>Jobs</button>} />}
      <FilterBar
        fields={[{ key: 'state', label: 'State', type: 'select', options: STATE_OPTIONS }]}
        value={filters}
        onChange={(v) => setFilters({ state: v.state ?? '' })}
      />
      {runs.isLoading ? (
        <Spinner label="Loading runs" />
      ) : runs.error ? (
        <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
      ) : (runs.data?.items ?? []).length === 0 ? (
        <EmptyState title="No runs" description="Run a job from its page to see runs here." />
      ) : (
        <DataTable<Run>
          columns={columns}
          rows={runs.data?.items ?? []}
          height={embedded ? 320 : 560}
          csvName="job-runs"
          onRowClick={(row) => nav(`${BASE}/runs/${runIdOf(row)}`)}
        />
      )}
    </>
  );
}

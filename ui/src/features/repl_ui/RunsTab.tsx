import { Link } from 'react-router-dom';
import { DataTable, EmptyState, ErrorState, RelativeTime, Spinner, StatusBadge, type Column } from '../../shell/components';
import { useRuns } from './api';
import type { ReplJob, ReplRun } from './model';

export function JobSelect({ jobs, value, onChange }: { jobs: ReplJob[]; value: number | null; onChange: (id: number | null) => void }) {
  return (
    <select className="sk-input" aria-label="Job" value={value ?? ''} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}>
      <option value="">Select job...</option>
      {jobs.map((j) => (
        <option key={j.id} value={j.id}>{j.name}</option>
      ))}
    </select>
  );
}

export default function RunsTab({ jobs, jobId, onJob }: { jobs: ReplJob[]; jobId: number | null; onJob: (id: number | null) => void }) {
  const runs = useRuns(jobId);
  const cols: Column<ReplRun>[] = [
    { key: 'started_at', label: 'Started', width: 120, render: (v) => <RelativeTime value={String(v)} /> },
    { key: 'trigger', label: 'Trigger', width: 90 },
    { key: 'status', label: 'Status', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'duration_s', label: 'Duration', type: 'duration', width: 90 },
    { key: 'rows_read', label: 'Rows read', type: 'number', width: 100 },
    { key: 'rows_written', label: 'Rows written', type: 'number', width: 110 },
    {
      key: 'trino_query_ids', label: 'Queries', width: 200,
      render: (v) =>
        Array.isArray(v) && v.length ? (
          <span>
            {(v as string[]).map((q) => (
              <Link key={q} to={`/insights/queries/${q}`} style={{ marginRight: 6 }}>{q.slice(-8)}</Link>
            ))}
          </span>
        ) : '-',
    },
    { key: 'error', label: 'Error', width: 320, render: (v) => (v ? <span title={String(v)}>{String(v)}</span> : '') },
  ];
  return (
    <div>
      <div style={{ marginBottom: 8 }}><JobSelect jobs={jobs} value={jobId} onChange={onJob} /></div>
      {jobId == null ? (
        <EmptyState title="Select a job" />
      ) : runs.isLoading ? (
        <Spinner label="Loading runs" />
      ) : runs.error ? (
        <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
      ) : (
        <DataTable columns={cols} rows={runs.data?.items ?? []} height={420} csvName="repl-runs" emptyText="No runs yet" />
      )}
    </div>
  );
}

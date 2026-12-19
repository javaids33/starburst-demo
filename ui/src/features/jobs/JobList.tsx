import { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  Spinner,
  StatusBadge,
  describeCron,
  type Column,
} from '../../shell/components';
import { useFeatureInstalled } from '../../shell/api';
import { BASE } from './shared';
import { useJobSchedules, useJobs, type Job } from './api';

function ScheduleCell({ jobId }: { jobId: string }) {
  const s = useJobSchedules(jobId, true);
  const first = s.data?.items[0];
  if (!first) return <span className="sk-muted">-</span>;
  return <span title={first.cron}>{describeCron(first.cron, first.timezone)}</span>;
}

export function JobList() {
  const nav = useNavigate();
  const jobs = useJobs();
  const scheduled = useFeatureInstalled('schedules');

  const columns = useMemo<Column<Job>[]>(() => {
    const cols: Column<Job>[] = [
      { key: 'name', label: 'Name', width: 240 },
      { key: 'team', label: 'Team', width: 120 },
      {
        key: 'last_run_state',
        label: 'Last run',
        width: 110,
        render: (v) => (v ? <StatusBadge state={String(v)} /> : <span className="sk-muted">-</span>),
      },
      { key: 'enabled', label: 'Enabled', width: 80, render: (v) => (v ? 'yes' : 'no') },
      { key: 'current_version', label: 'Version', type: 'number', width: 80 },
    ];
    if (scheduled) cols.push({ key: 'id', label: 'Schedule', width: 200, render: (_v, row) => <ScheduleCell jobId={row.id} /> });
    cols.push(
      { key: 'generated', label: 'Source', width: 110, render: (v) => (v ? <span className="sk-badge" data-tone="info">generated</span> : 'manual') },
      { key: 'created_at', label: 'Created', type: 'time', width: 160 },
    );
    return cols;
  }, [scheduled]);

  const header = (
    <PageHeader
      title="Jobs"
      subtitle="Versioned SQL jobs. Each save creates a new version; roll back from the Versions tab."
      actions={
        <>
          <button type="button" className="sk-btn" onClick={() => nav(`${BASE}/runs`)}>
            All runs
          </button>
          <button type="button" className="sk-btn jobs-primary" onClick={() => nav(`${BASE}/new`)}>
            New job
          </button>
        </>
      }
    />
  );

  if (jobs.isLoading) return <>{header}<Spinner label="Loading jobs" /></>;
  if (jobs.error) return <>{header}<ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} /></>;
  const items = jobs.data?.items ?? [];
  if (items.length === 0) {
    return (
      <>
        {header}
        <EmptyState title="No jobs yet" description="Create a job with one or more SQL statements." action={<button type="button" className="sk-btn" onClick={() => nav(`${BASE}/new`)}>New job</button>} />
      </>
    );
  }
  return (
    <>
      {header}
      <DataTable<Job> columns={columns} rows={items} height={560} csvName="jobs" onRowClick={(row) => nav(`${BASE}/${row.id}`)} />
    </>
  );
}

import { useState } from 'react';
import { DataTable, EmptyState, ErrorState, RelativeTime, Spinner, StatusBadge, fmtDuration, type Column } from '../../shell/components';
import { replApi, useJobs, useSchedules, useWrite } from './api';
import JobWizard from './JobWizard';
import { jobState, lagSeconds, type ReplJob, type Schedule } from './model';

type Row = ReplJob & { cron: string | null };

export default function JobsTab({ onOpenRuns }: { onOpenRuns: (id: number) => void }) {
  const jobs = useJobs();
  const schedules = useSchedules();
  const [wizard, setWizard] = useState(false);
  const run = useWrite((id: number) => replApi.run(id), 'Run started');
  const pause = useWrite((id: number) => replApi.pause(id), 'Job paused');
  const resume = useWrite((id: number) => replApi.resume(id), 'Job resumed');

  const byJob = new Map<string, Schedule>((schedules.data ?? []).map((s) => [s.target_id, s]));
  const rows: Row[] = (jobs.data ?? []).map((j) => ({ ...j, cron: byJob.get(String(j.id))?.cron ?? null }));

  const cols: Column<Row>[] = [
    { key: 'name', label: 'Job', width: 160 },
    { key: 'src', label: 'Source', width: 220, render: (_v, r) => `${r.source_catalog}.${r.src_schema}.${r.src_table}` },
    { key: 'tgt', label: 'Target', width: 220, render: (_v, r) => `${r.target_catalog}.${r.target_schema}.${r.target_table}` },
    { key: 'mode', label: 'Mode', width: 100 },
    { key: 'cron', label: 'Schedule', width: 120, render: (v) => (v ? <code>{String(v)}</code> : '-') },
    { key: 'state', label: 'State', width: 100, render: (_v, r) => <StatusBadge state={jobState(r)} /> },
    { key: 'last_status', label: 'Last run', width: 170, render: (v, r) =>
        v ? (
          <span>
            <StatusBadge state={String(v)} />
            {String(v) === 'failed' && (
              <button type="button" className="sk-btn" style={{ marginLeft: 4 }} aria-label={`Error of ${r.name}`} onClick={() => onOpenRuns(r.id)}>Error</button>
            )}
          </span>
        ) : '-',
    },
    {
      key: 'last_success_at', label: 'Lag', width: 130,
      render: (v) => {
        const lag = lagSeconds(v as string | null);
        return lag == null ? '-' : <span title={String(v)}>{fmtDuration(lag)}</span>;
      },
    },
    { key: 'last_run_at', label: 'Started', width: 110, render: (v) => (v ? <RelativeTime value={String(v)} /> : '-') },
    {
      key: 'actions', label: 'Actions', width: 260,
      render: (_v, r) => (
        <span style={{ display: 'flex', gap: 4 }}>
          <button type="button" className="sk-btn" aria-label={`Run ${r.name}`} disabled={!r.enabled || !!r.paused_reason} onClick={() => run.mutate(r.id)}>Run now</button>
          {r.paused_reason ? (
            <button type="button" className="sk-btn" aria-label={`Resume ${r.name}`} title={r.paused_reason} onClick={() => resume.mutate(r.id)}>Resume</button>
          ) : (
            <button type="button" className="sk-btn" aria-label={`Pause ${r.name}`} onClick={() => pause.mutate(r.id)}>Pause</button>
          )}
          <button type="button" className="sk-btn" aria-label={`Runs of ${r.name}`} onClick={() => onOpenRuns(r.id)}>Runs</button>
        </span>
      ),
    },
  ];

  return (
    <div>
      <div style={{ marginBottom: 8 }}>
        <button type="button" className="sk-btn sk-btn-primary" onClick={() => setWizard(true)}>New job</button>
      </div>
      {jobs.isLoading ? (
        <Spinner label="Loading jobs" />
      ) : jobs.error ? (
        <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No replication jobs" description="Create one to replicate a source table into Iceberg." />
      ) : (
        <DataTable columns={cols} rows={rows} height={420} csvName="repl-jobs" />
      )}
      <JobWizard open={wizard} onClose={() => setWizard(false)} />
    </div>
  );
}

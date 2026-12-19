import { useEffect, useState } from 'react';
import { ConfirmDialog, DataTable, EmptyState, ErrorState, JsonViewer, RelativeTime, Spinner, type Column } from '../../shell/components';
import { replApi, useReconcileRuns, useWrite } from './api';
import { JobSelect } from './RunsTab';
import { countValue, type ReconcileRun, type ReplJob } from './model';

export default function ReconcileTab({ jobs, jobId, onJob }: { jobs: ReplJob[]; jobId: number | null; onJob: (id: number | null) => void }) {
  const runs = useReconcileRuns(jobId);
  const [mode, setMode] = useState<'counts' | 'keys'>('counts');
  const [confirm, setConfirm] = useState(false);
  const go = useWrite((a: { deletes: boolean }) => replApi.reconcile(jobId as number, mode, a.deletes), 'Reconcile finished');
  const job = jobs.find((j) => j.id === jobId);
  const hasPk = !job || job.pk_columns.length > 0;
  useEffect(() => {
    if (!hasPk) setMode('counts');
  }, [hasPk]);
  const cols: Column<ReconcileRun>[] = [
    { key: 'ran_at', label: 'Ran', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
    { key: 'mode', label: 'Mode', width: 80 },
    { key: 'source_count', label: 'Source rows', type: 'number', width: 110, render: (v, r) => (r.error ? '-' : (countValue(v) ?? '-')) },
    { key: 'target_count', label: 'Target rows', type: 'number', width: 110, render: (v, r) => (r.error ? '-' : (countValue(v) ?? '-')) },
    { key: 'missing_in_target', label: 'Missing in target', type: 'number', width: 130, render: (v, r) => (r.error ? '-' : (countValue(v) ?? '-')) },
    { key: 'extra_in_target', label: 'Extra in target', type: 'number', width: 120, render: (v, r) => (r.error ? '-' : (countValue(v) ?? '-')) },
    { key: 'applied', label: 'Deletes applied', width: 120, render: (v) => (v ? 'yes' : 'no') },
    { key: 'extra_keys_sample', label: 'Extra keys (sample)', width: 240, render: (v) => (v ? <JsonViewer value={v} /> : '') },
    { key: 'error', label: 'Error', width: 240, render: (v) => (v ? <span title={String(v)}>{String(v)}</span> : '') },
  ];
  return (
    <div>
      <div style={{ display: 'flex', gap: 8, marginBottom: 8, alignItems: 'center' }}>
        <JobSelect jobs={jobs} value={jobId} onChange={onJob} />
        <select className="sk-input" aria-label="Reconcile mode" value={mode} onChange={(e) => setMode(e.target.value as 'counts' | 'keys')}>
          <option value="counts">counts</option>
          <option value="keys" disabled={!hasPk}>{hasPk ? 'keys (bucketed checksums)' : 'keys (needs primary key columns on the job)'}</option>
        </select>
        <button type="button" className="sk-btn sk-btn-primary" disabled={jobId == null || go.isPending} onClick={() => go.mutate({ deletes: false })}>Reconcile</button>
        <button type="button" className="sk-btn sk-btn-danger" disabled={jobId == null || mode !== 'keys' || go.isPending} onClick={() => setConfirm(true)}>
          Reconcile and delete extras
        </button>
      </div>
      {jobId == null ? <EmptyState title="Select a job" /> : runs.isLoading ? <Spinner label="Loading" /> : runs.error ? <ErrorState error={runs.error} /> : (
        <DataTable columns={cols} rows={runs.data ?? []} height={360} csvName="repl-reconcile" emptyText="No reconcile runs yet" />
      )}
      <ConfirmDialog
        open={confirm}
        danger
        title="Delete extra rows from the target?"
        body="Rows that exist in the target but no longer in the source will be deleted."
        confirmText="Delete extras"
        typedName={job?.name}
        onCancel={() => setConfirm(false)}
        onConfirm={() => {
          setConfirm(false);
          go.mutate({ deletes: true });
        }}
      />
    </div>
  );
}

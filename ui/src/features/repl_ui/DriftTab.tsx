import { useEffect, useState } from 'react';
import { DataTable, EmptyState, ErrorState, JsonViewer, RelativeTime, Spinner, type Column } from '../../shell/components';
import { replApi, useDriftEvents, useDriftPolicy, useWrite } from './api';
import { JobSelect } from './RunsTab';
import type { DriftEvent, DriftPolicy, ReplJob } from './model';

const DEFAULT: DriftPolicy = { on_add: 'auto', on_drop: 'keep', on_type_change: 'pause' };

export default function DriftTab({ jobs, jobId, onJob }: { jobs: ReplJob[]; jobId: number | null; onJob: (id: number | null) => void }) {
  const events = useDriftEvents(jobId);
  const policy = useDriftPolicy(jobId);
  const [draft, setDraft] = useState<DriftPolicy>(DEFAULT);
  useEffect(() => {
    if (policy.data) setDraft({ ...DEFAULT, ...policy.data });
  }, [policy.data]);
  const check = useWrite((id: number) => replApi.checkDrift(id), 'Schema check done');
  const save = useWrite((p: DriftPolicy) => replApi.savePolicy(jobId as number, p), 'Policy saved');
  const sel = (k: 'on_add' | 'on_drop' | 'on_type_change', label: string, opts: string[]) => (
    <label>
      {label}{' '}
      <select className="sk-input" aria-label={label} value={String(draft[k])} onChange={(e) => setDraft({ ...draft, [k]: e.target.value } as DriftPolicy)}>
        {opts.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    </label>
  );
  const cols: Column<DriftEvent>[] = [
    { key: 'detected_at', label: 'Detected', width: 120, render: (v) => <RelativeTime value={String(v)} /> },
    { key: 'job_id', label: 'Job', width: 160, render: (v) => jobs.find((j) => j.id === v)?.name ?? String(v) },
    { key: 'action_taken', label: 'Action', width: 140 },
    { key: 'change', label: 'Change', width: 420, render: (v) => <JsonViewer value={v} /> },
  ];
  return (
    <div>
      <div style={{ display: 'flex', gap: 8, marginBottom: 8, alignItems: 'center' }}>
        <JobSelect jobs={jobs} value={jobId} onChange={onJob} />
        <button type="button" className="sk-btn" disabled={jobId == null} onClick={() => jobId != null && check.mutate(jobId)}>Check now</button>
      </div>
      {jobId != null && (
        <div style={{ display: 'flex', gap: 12, marginBottom: 8, alignItems: 'center' }}>
          {sel('on_add', 'On column added', ['auto', 'pause'])}
          {sel('on_drop', 'On column dropped', ['keep', 'pause'])}
          {sel('on_type_change', 'On type change', ['widen', 'pause'])}
          <button type="button" className="sk-btn sk-btn-primary" onClick={() => save.mutate(draft)}>Save policy</button>
        </div>
      )}
      {jobId == null ? <EmptyState title="Select a job" description="Pick a job to see its schema drift events." /> : events.isLoading ? <Spinner label="Loading drift events" /> : events.error ? <ErrorState error={events.error} /> : (events.data ?? []).length === 0 ? (
        <EmptyState title="No drift events recorded" description={jobs.find((j) => j.id === jobId)?.last_status === 'failed' ? 'The last run failed, so the schema may not have been compared. Use Check now once the job runs.' : undefined} />
      ) : (
        <DataTable columns={cols} rows={events.data ?? []} height={360} csvName="repl-drift" />
      )}
    </div>
  );
}

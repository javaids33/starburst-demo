import { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import {
  ConfirmDialog,
  DataTable,
  Drawer,
  EmptyState,
  ErrorState,
  Modal,
  PageHeader,
  SqlDiff,
  Spinner,
  Tabs,
  pushToast,
  type Column,
} from '../../shell/components';
import { BASE, kvFromMap, kvToMap, versionText, type KV } from './shared';
import { JobEditor } from './JobEditor';
import { RunsList } from './RunsList';
import { useJob, useJobVersion, useJobVersions, useRollback, useRunNow, runIdOf, type Job, type JobVersion, type ParamMap } from './api';

export function JobCreate() {
  return (
    <>
      <PageHeader title="New job" subtitle="Statements run in order on the same session." />
      <JobEditor />
    </>
  );
}

export function JobDetail() {
  const { id = '' } = useParams();
  const job = useJob(id);
  const current = useJobVersion(id, job.data?.current_version);
  const [tab, setTab] = useState('statements');
  const [runOpen, setRunOpen] = useState(false);

  if (job.isLoading) return <Spinner label="Loading job" />;
  if (job.error) return <ErrorState error={job.error} onRetry={() => void job.refetch()} />;
  const j: Job | undefined = job.data;
  if (!j) return <EmptyState title="Job not found" />;

  return (
    <>
      <PageHeader
        title={
          <>
            {j.name} {j.generated && <span className="sk-badge" data-tone="info">generated</span>}
          </>
        }
        subtitle={`v${j.current_version} · team ${j.team ?? '-'} · owner ${j.owner ?? '-'}`}
        actions={
          <button type="button" className="sk-btn jobs-primary" disabled={!current.data} onClick={() => setRunOpen(true)}>
            Run now
          </button>
        }
      />
      {current.error ? (
        <ErrorState error={current.error} />
      ) : (
        <Tabs
          value={tab}
          onChange={setTab}
          tabs={[
            {
              id: 'statements',
              label: 'Statements',
              content: current.data ? <JobEditor key={j.current_version} job={j} version={current.data} /> : <Spinner />,
            },
            { id: 'versions', label: 'Versions', content: <VersionsPanel job={j} current={current.data} /> },
            { id: 'runs', label: 'Runs', content: <RunsList jobId={j.id} embedded /> },
          ]}
        />
      )}
      {current.data && (
        <RunNowModal job={j} params={current.data.params} open={runOpen} onClose={() => setRunOpen(false)} />
      )}
    </>
  );
}

export function VersionsPanel({ job, current }: { job: Job; current?: JobVersion }) {
  const versions = useJobVersions(job.id);
  const rollback = useRollback(job.id);
  const qc = useQueryClient();
  const [sel, setSel] = useState<JobVersion | null>(null);
  const [confirm, setConfirm] = useState(false);

  const columns: Column<JobVersion>[] = [
    { key: 'version', label: 'Version', type: 'number', width: 90, render: (v) => (Number(v) === job.current_version ? `v${String(v)} (current)` : `v${String(v)}`) },
    { key: 'statements', label: 'Statements', type: 'number', width: 100, render: (_v, row) => row.statements?.length ?? 0 },
    { key: 'created_by', label: 'Created by', width: 160 },
    { key: 'created_at', label: 'Created', type: 'time', width: 170 },
  ];
  const items = [...(versions.data?.items ?? [])].sort((a, b) => b.version - a.version);

  const doRollback = () => {
    if (!sel) return;
    const target = sel.version;
    rollback.mutate(target, {
      onSuccess: () => {
        setConfirm(false);
        setSel(null);
        pushToast(`Rolled back to v${target} (saved as a new version)`, 'success');
        void qc.invalidateQueries({ queryKey: ['jobs'] });
      },
      onError: (e) => {
        setConfirm(false);
        pushToast(e instanceof Error ? e.message : 'Rollback failed', 'error', 8000);
      },
    });
  };

  if (versions.isLoading) return <Spinner label="Loading versions" />;
  if (versions.error) return <ErrorState error={versions.error} onRetry={() => void versions.refetch()} />;
  return (
    <>
      <DataTable<JobVersion> columns={columns} rows={items} height={320} csvName={`${job.name}-versions`} onRowClick={(row) => setSel(row)} />
      <Drawer open={!!sel} onClose={() => setSel(null)} title={sel ? `Version v${sel.version}` : ''}>
        {sel && (
          <>
            <p className="sk-muted">Diff from v{sel.version} (left) to the current version v{job.current_version} (right).</p>
            <SqlDiff original={versionText(sel)} modified={versionText(current)} height={360} />
            <div className="jobs-row">
              <button type="button" className="sk-btn jobs-primary" disabled={sel.version === job.current_version || job.generated} onClick={() => setConfirm(true)}>
                Roll back to v{sel.version}
              </button>
            </div>
          </>
        )}
      </Drawer>
      <ConfirmDialog
        open={confirm}
        title={`Roll back ${job.name} to v${sel?.version ?? ''}?`}
        body="Rollback copies that version forward as a new version. Earlier versions are not changed."
        confirmText="Roll back"
        onConfirm={doRollback}
        onCancel={() => setConfirm(false)}
      />
    </>
  );
}

export function RunNowModal({ job, params, open, onClose }: { job: Job; params: ParamMap; open: boolean; onClose: () => void }) {
  const nav = useNavigate();
  const run = useRunNow(job.id);
  const [values, setValues] = useState<KV[]>(() => kvFromMap(params));
  const [error, setError] = useState<string | null>(null);

  const submit = () => {
    setError(null);
    run.mutate(kvToMap(values), {
      onSuccess: (r) => {
        pushToast('Run queued', 'success');
        onClose();
        nav(`${BASE}/runs/${runIdOf(r)}`);
      },
      onError: (e) => setError(e instanceof Error ? e.message : 'Run failed to start'),
    });
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`Run ${job.name}`}
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="sk-btn jobs-primary" disabled={run.isPending} onClick={submit}>
            {run.isPending ? 'Starting...' : 'Run now'}
          </button>
        </>
      }
    >
      {error && <div className="jobs-error" role="alert">{error}</div>}
      {values.length === 0 ? (
        <p className="sk-muted">This job has no parameters.</p>
      ) : (
        <table className="jobs-kv">
          <tbody>
            {values.map((r, i) => (
              <tr key={r.key}>
                <td>{r.k}</td>
                <td>
                  <input aria-label={`Param ${r.k}`} value={r.v} onChange={(e) => setValues(values.map((x, j) => (j === i ? { ...x, v: e.target.value } : x)))} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Modal>
  );
}

import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  ConfirmDialog,
  DataTable,
  ErrorState,
  Gantt,
  KeyValueList,
  PageHeader,
  Spinner,
  StatusBadge,
  fmtDuration,
  pushToast,
  type Column,
} from '../../shell/components';
import { BASE, shortId } from './shared';
import { ACTIVE_STATES, runIdOf, useCancelRun, useRun, type RunStatement } from './api';

export function RunDetail() {
  const { runId = '' } = useParams();
  const nav = useNavigate();
  const run = useRun(runId);
  const cancel = useCancelRun(runId);
  const [confirm, setConfirm] = useState(false);

  if (run.isLoading) return <Spinner label="Loading run" />;
  if (run.error) return <ErrorState error={run.error} onRetry={() => void run.refetch()} />;
  const r = run.data;
  if (!r) return null;
  const active = ACTIVE_STATES.includes(r.state);

  const stmtColumns: Column<RunStatement>[] = [
    { key: 'idx', label: '#', type: 'number', width: 60, render: (v) => Number(v) + 1 },
    { key: 'state', label: 'State', width: 110, render: (v) => <StatusBadge state={String(v)} /> },
    {
      key: 'trino_query_id',
      label: 'Query',
      width: 260,
      render: (v) =>
        v ? (
          <Link className="sk-mono" to={`/insights/queries/${encodeURIComponent(String(v))}`}>
            {String(v)}
          </Link>
        ) : (
          <span className="sk-muted">-</span>
        ),
    },
    { key: 'rows', label: 'Rows', type: 'number', width: 90 },
    { key: 'started_at', label: 'Started', type: 'time', width: 160 },
    { key: 'finished_at', label: 'Finished', type: 'time', width: 160 },
    { key: 'error', label: 'Error', width: 320 },
  ];

  const gantt = r.statements
    .filter((s) => s.started_at)
    .map((s) => ({
      id: String(s.idx),
      label: `#${s.idx + 1}`,
      start: s.started_at as string,
      end: s.finished_at,
      state: s.state,
    }));

  return (
    <>
      <PageHeader
        title={
          <>
            Run {shortId(runIdOf(r))} <StatusBadge state={r.state} />
          </>
        }
        subtitle={`${r.job_name} · v${r.version} · ${r.trigger} trigger · attempt ${r.attempt}`}
        actions={
          <>
            <button type="button" className="sk-btn" onClick={() => nav(`${BASE}/${r.job_id}`)}>
              Open job
            </button>
            {active && (
              <button type="button" className="sk-btn" onClick={() => setConfirm(true)} disabled={cancel.isPending}>
                Cancel run
              </button>
            )}
          </>
        }
      />
      <KeyValueList
        items={[
          { label: 'Run id', value: <span className="sk-mono">{runIdOf(r)}</span> },
          { label: 'Run as', value: r.run_as ?? '-' },
          { label: 'Queued', value: r.queued_at ?? '-' },
          { label: 'Started', value: r.started_at ?? '-' },
          { label: 'Finished', value: r.finished_at ?? '-' },
          { label: 'Duration', value: fmtDuration(r.duration_s) },
          { label: 'Outputs', value: r.outputs?.length ? r.outputs.join(', ') : '-' },
        ]}
      />
      {r.error && (
        <div className="jobs-error" role="alert">
          {r.error}
        </div>
      )}
      <h3 className="jobs-h">Statement timeline</h3>
      {gantt.length === 0 ? <p className="sk-muted">No statement has started yet.</p> : <Gantt items={gantt} />}
      <h3 className="jobs-h">Statements</h3>
      <DataTable<RunStatement> columns={stmtColumns} rows={r.statements ?? []} height={Math.min(480, 40 + (r.statements?.length ?? 0) * 28)} sortable={false} csvName={`run-${shortId(runIdOf(r))}`} />
      <ConfirmDialog
        open={confirm}
        title="Cancel this run?"
        body="Running Trino queries for the current statement are cancelled and the remaining statements are skipped."
        confirmText="Cancel run"
        danger
        onConfirm={() =>
          cancel.mutate(undefined, {
            onSuccess: () => {
              setConfirm(false);
              pushToast('Cancel requested', 'info');
              void run.refetch();
            },
            onError: (e) => {
              setConfirm(false);
              pushToast(e instanceof Error ? e.message : 'Cancel failed', 'error', 8000);
            },
          })
        }
        onCancel={() => setConfirm(false)}
      />
    </>
  );
}

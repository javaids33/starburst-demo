import { useEffect, useState } from 'react';
import {
  ConfirmDialog, DataTable, EmptyState, ErrorState, Gantt, KeyValueList, PageHeader, RelativeTime, Spinner, errorMessage, pushToast,
  type Column,
} from '../../shell/components';
import { useRollout, useRunAction } from './api';
import { RunCharts } from './RunCharts';
import { PHASE_ORDER, canAbort, canRollback, isActive, phaseItems, policyOf, rolloutTone, shortReason, versionsLabel, watchRemainingS, formatCountdown } from './model';
import type { RolloutCheck, RolloutRun } from './types';

type Row = { ts: string; phase: string; ok: boolean; wall_s: number | null; error_rate: number | null; p95_wall_s: number | null; error: string };

const CHECK_COLUMNS: Column<Row>[] = [
  { key: 'ts', label: 'Time', type: 'time', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
  { key: 'phase', label: 'Phase', width: 100 },
  {
    key: 'ok', label: 'Probe', width: 80,
    render: (v) => <span className="sk-badge" data-tone={v ? 'success' : 'danger'}>{v ? 'ok' : 'failed'}</span>,
  },
  { key: 'wall_s', label: 'Wall', type: 'duration', width: 90, render: (v) => (v == null ? '-' : `${Number(v).toFixed(2)}s`) },
  { key: 'error_rate', label: 'Error rate', type: 'number', width: 100, render: (v) => (v == null ? '-' : Number(v).toFixed(3)) },
  { key: 'p95_wall_s', label: 'p95', type: 'duration', width: 90, render: (v) => (v == null ? '-' : `${Number(v).toFixed(2)}s`) },
  { key: 'error', label: 'Error' },
];

function toRows(checks: RolloutCheck[]): Row[] {
  return checks.map((c) => ({
    ts: c.ts,
    phase: c.phase,
    ok: c.ok,
    wall_s: c.wall_ms == null ? null : c.wall_ms / 1000,
    error_rate: c.error_rate,
    p95_wall_s: c.p95_wall_s,
    error: c.error ?? '',
  }));
}

export default function RunDetail({ id, onBack }: { id: number; onBack: () => void }) {
  const q = useRollout(id);
  const abort = useRunAction(id, 'abort');
  const rollback = useRunAction(id, 'rollback');
  const [confirm, setConfirm] = useState<'abort' | 'rollback' | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const watching = q.data?.state === 'watching';
  useEffect(() => {
    if (!watching) return;
    const t = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(t);
  }, [watching]);

  if (q.isLoading) return <Spinner label="Loading rollout" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data) return <EmptyState title="Rollout not found" />;
  const run: RolloutRun = q.data;
  const checks = run.checks ?? [];
  const policy = policyOf(run);

  const doConfirm = async () => {
    const which = confirm;
    setConfirm(null);
    if (!which) return;
    try {
      if (which === 'abort') await abort.mutateAsync();
      else await rollback.mutateAsync();
      pushToast(which === 'abort' ? 'Rollout aborted' : 'Rollback complete', 'success');
    } catch (e) {
      pushToast(errorMessage(e), 'error', 8000);
    }
  };

  const currentIdx = PHASE_ORDER.indexOf(run.state as (typeof PHASE_ORDER)[number]);
  const remaining = watchRemainingS(run, nowMs);
  const finishedLabel = run.finished_at ? <RelativeTime value={run.finished_at} refreshMs={5000} /> : 'still running';

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <button type="button" className="sk-btn" onClick={onBack} style={{ justifySelf: 'start' }}>
        Back to rollouts
      </button>
      <PageHeader
        title={`Rollout #${run.id}: ${run.catalog}`}
        subtitle={`${versionsLabel(run)} · connector ${run.connector ?? 'unknown'} · requested by ${run.requested_by ?? 'unknown'}`}
        actions={
          <div style={{ display: 'flex', gap: 8 }}>
            {canAbort(run.state) && (
              <button type="button" className="sk-btn" onClick={() => setConfirm('abort')} disabled={abort.isPending} title="Stop the rollout without rolling back">
                Abort
              </button>
            )}
          </div>
        }
      />

      <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
        <span className="sk-badge" data-tone={rolloutTone(run.state)} data-testid="run-state" style={{ fontSize: 14, padding: '4px 10px' }}>
          {run.state.replace('_', ' ')}
        </span>
        {isActive(run.state) && <span className="sk-muted">live, refreshing every 3s</span>}
        {run.reason && <span title={run.reason}>{shortReason(run.reason, 200)}</span>}
        {remaining != null && <span data-testid="watch-countdown">watch window: {formatCountdown(remaining)} left</span>}
        <span className="sk-muted">finished: {finishedLabel}</span>
      </div>

      {run.state !== 'rolled_back' && (
      <button
        type="button"
        className="sk-btn sk-btn-danger"
        data-testid="rollback-button"
        disabled={!canRollback(run.state) || rollback.isPending}
        onClick={() => setConfirm('rollback')}
        style={canRollback(run.state) ? { fontSize: 18, fontWeight: 700, padding: '14px 18px', width: '100%' } : { justifySelf: 'start' }}
      >
        Rollback to v{run.from_version ?? '?'}
      </button>
      )}

      <section aria-label="Phase timeline" style={{ display: 'grid', gap: 8 }}>
        <h3 style={{ margin: 0 }}>Phases</h3>
        <ol style={{ display: 'flex', gap: 8, listStyle: 'none', padding: 0, margin: 0, flexWrap: 'wrap' }}>
          {PHASE_ORDER.map((p, i) => {
            const done = currentIdx > i;
            const current = currentIdx === i;
            return (
              <li key={p} className="sk-badge" data-tone={current ? 'info' : done ? 'success' : 'muted'} aria-current={current ? 'step' : undefined}>
                {p}
              </li>
            );
          })}
        </ol>
        {checks.length > 0 ? <Gantt items={phaseItems(run)} /> : <div className="sk-muted">No phase activity yet.</div>}
      </section>

      <section aria-label="Charts" style={{ display: 'grid', gap: 8 }}>
        <h3 style={{ margin: 0 }}>Watch metrics</h3>
        <RunCharts checks={checks} policy={policy} />
      </section>

      <section aria-label="Probe results" style={{ display: 'grid', gap: 8 }}>
        <h3 style={{ margin: 0 }}>Probes and checks</h3>
        {checks.length === 0 ? (
          <EmptyState title="No checks yet" />
        ) : (
          <DataTable columns={CHECK_COLUMNS} rows={toRows(checks)} sortable csvName={`rollout-${run.id}-checks`} height={260} />
        )}
      </section>

      <section aria-label="Rollout properties" style={{ display: 'grid', gap: 8 }}>
        {run.reason && run.reason.length > shortReason(run.reason, 200).length && (
          <details>
            <summary>Full failure detail</summary>
            <pre style={{ whiteSpace: 'pre-wrap', fontFamily: 'var(--font-mono)' }}>{run.reason}</pre>
          </details>
        )}
        <h3 style={{ margin: 0 }}>Staged properties</h3>
        {Object.keys(run.props).length === 0 ? (
          <div className="sk-muted">No property changes (probes only).</div>
        ) : (
          <KeyValueList items={Object.entries(run.props).map(([k, v]) => ({ label: k, value: String(v) }))} />
        )}
      </section>

      <ConfirmDialog
        open={confirm === 'rollback'}
        title={`Roll back ${run.catalog}?`}
        body={`The live catalog returns to v${run.from_version ?? '?'}. Type the catalog name to confirm.`}
        confirmText="Roll back"
        typedName={run.catalog}
        danger
        onConfirm={() => void doConfirm()}
        onCancel={() => setConfirm(null)}
      />
      <ConfirmDialog
        open={confirm === 'abort'}
        title={`Abort rollout #${run.id}?`}
        body="The rollout stops. A canary is dropped; a live catalog keeps its current version."
        confirmText="Abort"
        onConfirm={() => void doConfirm()}
        onCancel={() => setConfirm(null)}
      />
    </div>
  );
}

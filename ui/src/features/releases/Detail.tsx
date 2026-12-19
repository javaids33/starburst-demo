import { Fragment, useState } from 'react';
import { ApiError } from '../../shell/api';
import {
  ConfirmDialog, EmptyState, ErrorState, KeyValueList, PageHeader, RelativeTime, Spinner, StatTile, Tabs, errorMessage, pushToast,
} from '../../shell/components';
import { useDeleteRelease, useDiff, useRelease, useReleaseAction, type ActionName } from './api';
import {
  actionsFor, defaultWindow, diffLineClass, fmtUtc, kindLabel, label, riskTone, stateTone, stepTone, windowToIso, type Action,
} from './model';
import type { DiffItem, ImpactObject, Release, Step } from './types';

const ACTION_LABEL: Record<Action, string> = {
  plan: 'Plan', approve: 'Approve', schedule: 'Schedule', unschedule: 'Unschedule', apply: 'Apply now', rollback: 'Roll back', delete: 'Delete',
};

function Badge({ tone, children }: { tone: string; children: React.ReactNode }) {
  return <span className="sk-badge" data-tone={tone}>{children}</span>;
}

function StepsTab({ steps }: { steps: Step[] }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!steps.length) return <EmptyState title="No plan yet" description="Plan the release to see the ordered statements." />;
  return (
    <table className="rel-steps" aria-label="Plan steps">
      <thead>
        <tr><th>#</th><th>Change</th><th>Object</th><th>Risk</th><th>Checks</th><th>Status</th></tr>
      </thead>
      <tbody>
        {steps.map((s) => {
          const errs = s.findings.filter((f) => f.severity === 'error').length;
          const warns = s.findings.filter((f) => f.severity === 'warning').length;
          return (
            <Fragment key={s.idx}>
              <tr className={open === s.idx ? 'rel-open' : undefined}>
                <td>{s.idx + 1}</td>
                <td><button type="button" className="rel-link" aria-expanded={open === s.idx} onClick={() => setOpen(open === s.idx ? null : s.idx)}>{kindLabel(s.kind)}</button></td>
                <td className="sk-mono">{s.object_fqn ?? '-'}</td>
                <td><Badge tone={riskTone(s.risk)}>{s.risk}</Badge></td>
                <td>
                  {errs > 0 && <Badge tone="danger">{errs} error{errs > 1 ? 's' : ''}</Badge>}{' '}
                  {warns > 0 && <Badge tone="warn">{warns} warning{warns > 1 ? 's' : ''}</Badge>}
                  {errs + warns === 0 && <span className="sk-muted">clean</span>}
                </td>
                <td><Badge tone={stepTone(s.status)}>{label(s.status)}</Badge></td>
              </tr>
              {open === s.idx && (
                <tr className="rel-open">
                  <td />
                  <td colSpan={5}>
                    <pre className="rel-sql">{s.sql}</pre>
                    {s.findings.map((f, i) => (
                      <div key={i} className="rel-finding" data-sev={f.severity}>{f.severity}: {f.message}</div>
                    ))}
                    {s.error && <div className="rel-finding" data-sev="error">failed: {s.error}</div>}
                    {s.rollback_info && (
                      <div className="rel-finding" data-sev="info">
                        rollback: {s.rollback_info.irreversible ? 'not reversible' : (s.rollback_info.rollback_sql ?? []).join('; ') || 'nothing to restore'}
                        {s.rollback_info.snapshot_id != null && ` (snapshot ${s.rollback_info.snapshot_id})`}
                        {s.rollback_info.note ? ` - ${s.rollback_info.note}` : ''}
                      </div>
                    )}
                    {s.query_id && <div className="sk-muted">Trino query <span className="sk-mono">{s.query_id}</span></div>}
                  </td>
                </tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

function ImpactTab({ impact }: { impact: ImpactObject[] }) {
  if (!impact.length) return <EmptyState title="No impact data" description="Plan the release to see downstream objects, usage and owners per object." />;
  return (
    <div>
      {impact.map((o) => (
        <section key={o.fqn} className="rel-obj" aria-label={`Impact of ${o.fqn}`}>
          <h4>
            {o.fqn} <Badge tone={riskTone(o.risk)}>{o.risk}</Badge>
            {o.new && <Badge tone="info">new</Badge>}
            <span className="sk-muted">{o.kinds.map(kindLabel).join(', ')}</span>
          </h4>
          <div className="sk-muted">
            {o.new ? 'created by this release' : `${o.queries_7d} reads in 7d by ${o.users_7d} user(s), ${o.queries_30d} in 30d`}
            {o.last_read ? `, last read ${new Date(o.last_read).toISOString().slice(0, 10)}` : ''}
          </div>
          {o.reasons.length > 0 && <div>{o.reasons.join('; ')}</div>}
          <div>Owners: {o.owners.length ? o.owners.join(', ') : <span className="sk-muted">none recorded</span>}</div>
          {o.impact_note && <div className="sk-muted">{o.impact_note}</div>}
          {o.downstream.length > 0 && (
            <table aria-label={`Downstream of ${o.fqn}`}>
              <thead><tr><th>Downstream ({o.downstream_total})</th><th>Kind</th><th>Dist</th><th>Owner</th><th>Reads 7d</th></tr></thead>
              <tbody>
                {o.downstream.map((d) => (
                  <tr key={d.fqn}><td className="sk-mono">{d.fqn}</td><td>{d.kind}</td><td>{d.distance}</td><td>{d.owner ?? '-'}</td><td>{d.queries_7d ?? 0}</td></tr>
                ))}
              </tbody>
            </table>
          )}
          {o.consumers.length > 0 && <div>Consumers: {o.consumers.map((c) => c.name).join(', ')}</div>}
        </section>
      ))}
    </div>
  );
}

function DiffView({ item }: { item: DiffItem }) {
  const lines = item.unified ? item.unified.split('\n') : [];
  return (
    <div>
      <h4 style={{ margin: '8px 0 2px' }}>{item.idx + 1}. {kindLabel(item.kind)} <span className="sk-mono">{item.object_fqn ?? ''}</span></h4>
      {lines.length ? (
        <div className="rel-diff" role="region" aria-label={`Diff of step ${item.idx + 1}`}>
          {lines.map((l, i) => <div key={i} className={diffLineClass(l)}>{l || ' '}</div>)}
        </div>
      ) : item.after ? (
        <div className="rel-diff"><div className="add">{item.after}</div></div>
      ) : <div className="sk-muted">No structural change to show; see the statement in the plan.</div>}
    </div>
  );
}

function DiffTab({ id, active }: { id: number; active: boolean }) {
  const diff = useDiff(id, active);
  if (diff.isLoading) return <Spinner />;
  if (diff.error) return <ErrorState error={diff.error} />;
  const items = diff.data?.items ?? [];
  if (!items.length) return <EmptyState title="Nothing to compare" description="Plan the release first." />;
  return <div>{items.map((i) => <DiffView key={i.idx} item={i} />)}</div>;
}

function Timeline({ rel }: { rel: Release }) {
  const events = rel.events ?? [];
  return (
    <ol className="rel-timeline" aria-label="Timeline">
      {events.map((e) => (
        <li key={e.id} data-ok={['applied', 'rolled_back', 'approved'].includes(e.event) ? 1 : undefined} data-bad={e.event.includes('failed') ? 1 : undefined}>
          <strong>{label(e.event)}</strong> <span className="sk-muted">{e.actor ?? 'system'}, <RelativeTime value={e.ts} /></span>
          {e.detail && <div className="sk-muted">{e.detail}</div>}
        </li>
      ))}
      {rel.state === 'scheduled' && rel.window_start && (
        <li><strong>apply window</strong> <span className="sk-muted">{fmtUtc(rel.window_start)} (upcoming)</span></li>
      )}
    </ol>
  );
}

export default function Detail({ id, onBack }: { id: number; onBack: () => void }) {
  const q = useRelease(id);
  const act = useReleaseAction(id);
  const del = useDeleteRelease(id);
  const [tab, setTab] = useState('plan');
  const [scheduling, setScheduling] = useState(false);
  const [when, setWhen] = useState(defaultWindow());
  const [confirm, setConfirm] = useState<'apply' | 'rollback' | 'delete' | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  if (q.isLoading) return <Spinner label="Loading release" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const rel = q.data;
  if (!rel) return null;
  const steps = rel.steps ?? [];
  const errors = rel.summary?.errors ?? 0;
  const canAdmin = !!rel.can_admin;
  const busy = act.isPending || rel.state === 'applying';

  function run(name: ActionName, body?: unknown, ok?: string) {
    setActionError(null);
    act.mutate({ action: name, body }, {
      onSuccess: () => { if (ok) pushToast(ok, 'success'); },
      onError: (e) => setActionError(e instanceof ApiError ? e.message : errorMessage(e)),
    });
  }
  function onAction(a: Action) {
    if (a === 'schedule') return setScheduling(true);
    if (a === 'apply' || a === 'rollback' || a === 'delete') return setConfirm(a);
    run(a, undefined, a === 'plan' ? 'Release planned' : a === 'approve' ? 'Release approved' : 'Release unscheduled');
  }

  const tabs = [
    { id: 'plan', label: `Plan (${steps.length})`, content: <StepsTab steps={steps} /> },
    { id: 'impact', label: `Impact (${rel.impact?.length ?? 0})`, content: <ImpactTab impact={rel.impact ?? []} /> },
    { id: 'diff', label: 'Diff', content: <DiffTab id={id} active={tab === 'diff'} /> },
    { id: 'timeline', label: 'Timeline', content: <Timeline rel={rel} /> },
    {
      id: 'source',
      label: 'Source',
      content: (
        <KeyValueList items={[
          { label: 'Kind', value: rel.source_kind },
          { label: 'Default catalog', value: rel.catalog ?? rel.summary?.default_catalog ?? '-' },
          { label: 'Validator', value: rel.summary?.validator ?? '-' },
          { label: 'Source', value: <pre className="rel-sql">{JSON.stringify(rel.source ?? {}, null, 2)}</pre> },
        ]} />
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title={<>{rel.name} <Badge tone={stateTone(rel.state)}>{label(rel.state)}</Badge> {rel.risk && <Badge tone={riskTone(rel.risk)}>{rel.risk} risk</Badge>}</>}
        subtitle={rel.description || `Release #${rel.id} to ${rel.target_env}`}
        actions={<button type="button" className="sk-btn" onClick={onBack}>Back to releases</button>}
      />
      {rel.state === 'scheduled' && rel.window_start && (
        <div className="rel-banner" data-tone="info">Scheduled to apply at <strong>{fmtUtc(rel.window_start)}</strong>. It is on the Calendar as a release.</div>
      )}
      {rel.state === 'applying' && <div className="rel-banner" data-tone="info">Applying, statement by statement... <Spinner /></div>}
      {rel.state === 'failed' && <div className="rel-banner" data-tone="danger">Failed: {rel.error}. Fix the cause and apply again to resume after the last successful step, or roll back what was applied.</div>}
      {rel.state === 'planned' && errors > 0 && <div className="rel-banner" data-tone="danger">The plan has {errors} validation error(s). Edit the source and plan again before approving.</div>}
      {rel.plan_error && <div className="rel-banner" data-tone="danger">Planning failed: {rel.plan_error}</div>}
      <div className="rel-tiles">
        <StatTile label="Steps" value={rel.summary?.steps ?? 0} />
        <StatTile label="Objects touched" value={rel.summary?.objects ?? 0} />
        <StatTile label="Downstream objects" value={rel.summary?.downstream_total ?? 0} />
        <StatTile label="Warnings" value={rel.summary?.warnings ?? 0} />
        <StatTile label="Errors" value={errors} />
        <StatTile label="Target" value={rel.target_env} />
      </div>
      <div className="rel-actions" role="group" aria-label="Release actions">
        {actionsFor(rel.state, errors).map(({ action, admin, primary }) => (
          <button key={action} type="button" className={`sk-btn${primary ? ' sk-btn-primary' : ''}${action === 'rollback' || action === 'delete' ? ' sk-btn-danger' : ''}`}
            disabled={busy || (admin && !canAdmin) || (action === 'approve' && errors > 0)}
            title={admin && !canAdmin ? 'Admins only' : undefined}
            onClick={() => onAction(action)}>
            {ACTION_LABEL[action]}
          </button>
        ))}
        {rel.summary?.owners && rel.summary.owners.length > 0 && <span className="sk-muted">Notifies: {rel.summary.owners.join(', ')}</span>}
      </div>
      {scheduling && (
        <div className="rel-banner" role="group" aria-label="Schedule apply window">
          <label>Apply window (UTC){' '}
            <input type="datetime-local" className="sk-input" aria-label="Apply window" value={when} onChange={(e) => setWhen(e.target.value)} />
          </label>{' '}
          <button type="button" className="sk-btn sk-btn-primary" disabled={!when || busy}
            onClick={() => { run('schedule', { window_start: windowToIso(when) }, 'Release scheduled'); setScheduling(false); }}>
            Schedule
          </button>{' '}
          <button type="button" className="sk-btn" onClick={() => setScheduling(false)}>Cancel</button>
        </div>
      )}
      {actionError && <div className="sk-error" role="alert">{actionError}</div>}
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
      <ConfirmDialog
        open={confirm === 'apply'} title="Apply release now" confirmText="Apply" danger={rel.risk === 'high' || rel.risk === 'critical'}
        body={<span>Run {steps.length} statement(s) against {rel.target_env} now, outside the apply window? Rollback info is recorded first.</span>}
        onConfirm={() => { setConfirm(null); run('apply', undefined, 'Apply started'); }} onCancel={() => setConfirm(null)}
      />
      <ConfirmDialog
        open={confirm === 'rollback'} title="Roll back release" confirmText="Roll back" danger typedName={rel.name}
        body={<span>Restore the objects this release changed (Iceberg snapshots, previous view definitions). Irreversible steps (drops) are skipped.</span>}
        onConfirm={() => { setConfirm(null); run('rollback', undefined, 'Rollback started'); }} onCancel={() => setConfirm(null)}
      />
      <ConfirmDialog
        open={confirm === 'delete'} title="Delete release" confirmText="Delete" danger
        body={<span>Delete release #{rel.id} and its plan?</span>}
        onConfirm={() => { setConfirm(null); del.mutate(undefined, { onSuccess: onBack, onError: (e) => setActionError(errorMessage(e)) }); }} onCancel={() => setConfirm(null)}
      />
    </div>
  );
}

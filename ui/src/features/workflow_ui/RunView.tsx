import { useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useFeatureInstalled } from '../../shell/api';
import { getFeaturePanels } from '../../shell/extensions';
import {
  DagView,
  ErrorState,
  KeyValueList,
  PageHeader,
  Spinner,
  StatusBadge,
  Tabs,
  errorMessage,
  fmtDuration,
  useToast,
} from '../../shell/components';
import {
  TERMINAL_RUN,
  useAcceptSuggestion,
  useDagRun,
  useDagVersions,
  useJobRun,
  useRunAction,
  useRunDag,
  useSuggestions,
  type NodeRun,
} from './api';
import { RunGantt } from './RunGantt';
import { ellipsize, queryIdFrom, toneState, waitingOn } from './graph';

const RETRYABLE = ['failed', 'upstream_failed', 'held'];

function NodeDetail({ node, upstream }: { node: NodeRun; upstream: string[] }) {
  const jr = useJobRun(node.job_run_id);
  const stmts = jr.data?.statements ?? [];
  return (
    <aside className="wf-inspector" aria-label="Node detail">
      <h3>{node.node_key}</h3>
      <div className="wf-muted">{node.job_name}</div>
      <StatusBadge state={node.state} />
      {node.hold_reason && (
        <div className="wf-note" data-testid="hold-reason">
          {node.hold_reason}
        </div>
      )}
      {node.state === 'held' && upstream.length > 0 && (
        <div className="wf-note wf-hold-note" data-testid="held-upstream">
          Held because upstream did not succeed: {upstream.join(', ')}. Retry failed upstreams to release it.
        </div>
      )}
      {(node.error || jr.data?.error) && <pre className="wf-error">{node.error || jr.data?.error}</pre>}
      {(() => {
        const qid = queryIdFrom(node.error ?? jr.data?.error);
        return qid && !stmts.some((x) => x.trino_query_id === qid) ? (
          <div>
            Failing query: <Link to={`/insights/queries/${qid}`}>{qid}</Link>
          </div>
        ) : null;
      })()}
      <h4>Statements</h4>
      {jr.isLoading && <Spinner />}
      <ul>
        {stmts.map((s) => (
          <li key={s.idx}>
            #{s.idx + 1} <StatusBadge state={s.state} />{' '}
            {(() => {
              const qid = s.trino_query_id ?? queryIdFrom(s.error);
              return qid ? (
                <Link to={`/insights/queries/${qid}`}>{qid}</Link>
              ) : (
                <span className="wf-muted">no Trino query id recorded</span>
              );
            })()}
            {s.sql && <pre className="wf-sql">{s.sql}</pre>}
            {s.error && <div className="wf-error">{s.error}</div>}
          </li>
        ))}
        {!jr.isLoading && stmts.length === 0 && <li className="wf-muted">No statements recorded</li>}
      </ul>
      {node.outputs && node.outputs.length > 0 && (
        <>
          <h4>Outputs</h4>
          <ul>
            {node.outputs.map((o) => (
              <li key={o}>
                <code>{o}</code>
              </li>
            ))}
          </ul>
        </>
      )}
    </aside>
  );
}

function Suggestions({ dagId }: { dagId: string }) {
  const q = useSuggestions(dagId, true);
  const accept = useAcceptSuggestion(dagId);
  const toast = useToast();
  const items = q.data?.items ?? [];
  return (
    <section className="wf-suggest" aria-label="Suggested dependencies">
      <h3>Suggested dependencies</h3>
      {q.isLoading && <Spinner />}
      {!q.isLoading && items.length === 0 && <div className="wf-muted">No suggestions</div>}
      <ul>
        {items.map((s) => (
          <li key={`${s.from}>${s.to}`}>
            <code>
              {s.from} {'→'} {s.to}
            </code>{' '}
            {s.confidence != null && <span className="wf-muted">seen {s.confidence}x</span>}
            <button
              type="button"
              className="sk-btn"
              disabled={accept.isPending}
              onClick={() => accept.mutate(s, { onSuccess: () => toast.success('Edge added in a new version'), onError: (e) => toast.error(errorMessage(e)) })}
            >
              Accept
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function RunView() {
  const { id, runId } = useParams();
  const nav = useNavigate();
  const toast = useToast();
  const run = useDagRun(runId);
  const versions = useDagVersions(id);
  const rerun = useRunDag(id);
  const retry = useRunAction(runId ?? '', 'retry_failed');
  const cancel = useRunAction(runId ?? '', 'cancel');
  const suggestionsOn = useFeatureInstalled('dag_edge_inference');
  const [selected, setSelected] = useState<string | null>(null);

  const spec = versions.data?.items.find((v) => v.version === run.data?.version);
  const nodeRuns = useMemo(() => run.data?.nodes ?? [], [run.data]);
  const byKey = useMemo(() => new Map(nodeRuns.map((n) => [n.node_key, n])), [nodeRuns]);
  const states = useMemo(() => Object.fromEntries(nodeRuns.map((n) => [n.node_key, n.state])), [nodeRuns]);

  if (run.isLoading) return <Spinner />;
  if (run.error || !run.data) return <ErrorState error={run.error ?? new Error('run not found')} />;
  const r = run.data;
  const edges = (spec?.edges ?? []).map((e) => ({ source: e.from, target: e.to }));
  const dagNodes = (spec?.nodes ?? nodeRuns.map((n) => ({ key: n.node_key }))).map((n) => {
    const nr = byKey.get(n.key);
    return {
      id: n.key,
      label: n.key,
      kind: nr?.job_name ? ellipsize(nr.job_name, 26) : undefined,
      state: toneState(nr?.state),
      badges: nr && ['held', 'failed', 'upstream_failed', 'skipped'].includes(nr.state) ? [nr.state.replace('_', ' ')] : undefined,
    };
  });
  const waiting = waitingOn(spec?.edges ?? [], states);
  const heldNodes = nodeRuns.filter((n) => n.state === 'held');
  const failedNodes = nodeRuns.filter((n) => n.state === 'failed');
  const running = !TERMINAL_RUN.includes(r.state);
  const canRetry = nodeRuns.some((n) => RETRYABLE.includes(n.state)) && r.state !== 'running';
  const selNode = selected ? byKey.get(selected) : undefined;
  const panels = getFeaturePanels('dag.run');

  const act = (m: typeof retry, ok: string) =>
    m.mutate(undefined, { onSuccess: () => toast.success(ok), onError: (e) => toast.error(errorMessage(e)) });

  return (
    <div className="wf-page">
      <PageHeader
        title={
          <span>
            <Link to={`/workflows/dags/${id}`}>{r.dag_name}</Link> / run {String(r.run_id).slice(0, 8)}
          </span>
        }
        subtitle={<StatusBadge state={r.state} />}
        actions={
          <>
            <button
              type="button"
              className="sk-btn"
              disabled={rerun.isPending}
              onClick={() => rerun.mutate(undefined, { onSuccess: (x) => nav(`/workflows/dags/${id}/runs/${x.run_id}`), onError: (e) => toast.error(errorMessage(e)) })}
            >
              Run
            </button>
            <button type="button" className="sk-btn" disabled={!canRetry || retry.isPending} onClick={() => act(retry, 'Retrying failed nodes')}>
              Retry failed
            </button>
            <button type="button" className="sk-btn sk-btn-danger" disabled={!running || cancel.isPending} onClick={() => act(cancel, 'Run cancelled')}>
              Cancel
            </button>
          </>
        }
      />
      {waiting.length > 0 && running && (
        <div className="wf-note" role="status" data-testid="waiting-banner">
          waiting on: {waiting.join(', ')}
        </div>
      )}
      {failedNodes.length > 0 && (
        <div className="wf-error" role="status" data-testid="failed-banner">
          {failedNodes.map((n) => (
            <div key={n.node_key}>
              <strong>{n.node_key}</strong> failed
              {heldNodes.length > 0 ? ` -> ${heldNodes.map((h) => h.node_key).join(', ')} held` : ''}
              {n.error ? `: ${ellipsize(n.error.split(/\r?\n/)[0], 160)}` : ''}
            </div>
          ))}
        </div>
      )}
      {heldNodes.length > 0 && (
        <div className="wf-note" role="status">
          {heldNodes.map((n) => (
            <div key={n.node_key}>
              <strong>{n.node_key}</strong>: {n.hold_reason ?? 'held'}
            </div>
          ))}
        </div>
      )}
      <KeyValueList
        items={[
          { label: 'Version', value: r.version },
          { label: 'Trigger', value: r.trigger },
          { label: 'Duration', value: fmtDuration(r.duration_s) },
          { label: 'Started', value: r.started_at ?? '' },
        ]}
      />
      <Tabs
        tabs={[
          {
            id: 'graph',
            label: 'Graph',
            content: (
              <div className="wf-editor wf-run">
                <div className="wf-canvas">
                  <DagView key={`${r.version}:${dagNodes.length}`} nodes={dagNodes} edges={edges} onNodeClick={setSelected} height={460} />
                </div>
                {selNode ? <NodeDetail node={selNode} upstream={(spec?.edges ?? []).filter((e) => e.to === selNode.node_key && !['succeeded', 'skipped'].includes(states[e.from] ?? '')).map((e) => e.from)} /> : <aside className="wf-inspector wf-muted">Click a node for statements, errors and query links.</aside>}
              </div>
            ),
          },
          { id: 'gantt', label: 'Gantt', content: <RunGantt nodes={nodeRuns} edges={spec?.edges ?? []} onSelect={setSelected} /> },
        ]}
      />
      {panels.map((p) => (
        <p.Component key={p.id} dagId={id} runId={runId} run={r} />
      ))}
      {suggestionsOn && id && <Suggestions dagId={id} />}
    </div>
  );
}

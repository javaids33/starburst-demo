import { useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useFeatureInstalled } from '../../shell/api';
import { getFeaturePanels } from '../../shell/extensions';
import {
  DagView,
  ErrorState,
  Gantt,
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
import { waitingOn } from './graph';

const RETRYABLE = ['failed', 'upstream_failed', 'held'];

function NodeDetail({ node }: { node: NodeRun }) {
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
      {(node.error || jr.data?.error) && <pre className="wf-error">{node.error || jr.data?.error}</pre>}
      <h4>Statements</h4>
      {jr.isLoading && <Spinner />}
      <ul>
        {stmts.map((s) => (
          <li key={s.idx}>
            #{s.idx + 1} <StatusBadge state={s.state} />{' '}
            {s.trino_query_id && <Link to={`/insights/queries/${s.trino_query_id}`}>{s.trino_query_id}</Link>}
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
    return { id: n.key, label: n.key, kind: nr?.job_name ?? undefined, state: nr?.state };
  });
  const waiting = waitingOn(spec?.edges ?? [], states);
  const heldNodes = nodeRuns.filter((n) => n.state === 'held');
  const running = !TERMINAL_RUN.includes(r.state);
  const canRetry = nodeRuns.some((n) => RETRYABLE.includes(n.state)) && r.state !== 'running';
  const selNode = selected ? byKey.get(selected) : undefined;
  const panels = getFeaturePanels('dag.run');

  const act = (m: typeof retry, ok: string) =>
    m.mutate(undefined, { onSuccess: () => toast.success(ok), onError: (e) => toast.error(errorMessage(e)) });

  const gantt = nodeRuns
    .filter((n) => n.started_at)
    .map((n) => ({ id: n.node_key, label: n.node_key, start: n.started_at as string, end: n.finished_at, state: n.state }));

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
                  <DagView nodes={dagNodes} edges={edges} onNodeClick={setSelected} highlight={selected ? new Set([selected]) : undefined} height={460} />
                </div>
                {selNode ? <NodeDetail node={selNode} /> : <aside className="wf-inspector wf-muted">Click a node for statements, errors and query links.</aside>}
              </div>
            ),
          },
          { id: 'gantt', label: 'Gantt', content: <Gantt items={gantt} /> },
        ]}
      />
      {panels.map((p) => (
        <p.Component key={p.id} dagId={id} runId={runId} run={r} />
      ))}
      {suggestionsOn && id && <Suggestions dagId={id} />}
    </div>
  );
}

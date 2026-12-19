import { useCallback, useEffect, useMemo, useState, type DragEvent } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { getFeaturePanels } from '../../shell/extensions';
import {
  DataTable,
  Drawer,
  ErrorState,
  PageHeader,
  RelativeTime,
  Spinner,
  StatusBadge,
  Tabs,
  DagView,
  errorMessage,
  useToast,
  type Column,
} from '../../shell/components';
import {
  TRIGGER_RULES,
  useDag,
  useDagRuns,
  useDagVersions,
  useJobs,
  useRunDag,
  useSaveDag,
  type DagEdgeSpec,
  type DagNodeSpec,
  type DagRunRow,
  type DagVersion,
  type JobRow,
  type TriggerRule,
} from './api';
import { ellipsize, holdSummary, uniqueKey, wouldCycle } from './graph';

const DRAG_TYPE = 'application/x-console-job';

function Palette({ jobs, disabled, onAdd }: { jobs: JobRow[]; disabled: boolean; onAdd: (j: JobRow) => void }) {
  const [q, setQ] = useState('');
  const list = jobs.filter((j) => j.name.toLowerCase().includes(q.toLowerCase()));
  return (
    <aside className="wf-palette" aria-label="Job palette">
      <h3>Jobs</h3>
      <input className="sk-input" placeholder="Filter jobs" aria-label="Filter jobs" value={q} onChange={(e) => setQ(e.target.value)} />
      <ul>
        {list.map((j) => (
          <li
            key={j.id}
            draggable={!disabled}
            onDragStart={(e) => e.dataTransfer.setData(DRAG_TYPE, j.id)}
            data-testid={`palette-${j.name}`}
          >
            <span title={j.description ?? j.name}>{j.name}</span>
            <button type="button" className="sk-btn" disabled={disabled} onClick={() => onAdd(j)} aria-label={`Add ${j.name}`}>
              +
            </button>
          </li>
        ))}
        {list.length === 0 && <li className="wf-muted">No jobs</li>}
      </ul>
    </aside>
  );
}

function Inspector({
  node,
  edges,
  readOnly,
  onChange,
  onRemove,
  onRemoveEdge,
}: {
  node: DagNodeSpec | undefined;
  edges: DagEdgeSpec[];
  readOnly: boolean;
  onChange: (patch: Partial<DagNodeSpec>) => void;
  onRemove: () => void;
  onRemoveEdge: (e: DagEdgeSpec) => void;
}) {
  if (!node) return <aside className="wf-inspector wf-muted">Select a node to edit its trigger rule and freshness hold.</aside>;
  const mine = edges.filter((e) => e.from === node.key || e.to === node.key);
  return (
    <aside className="wf-inspector" aria-label="Inspector">
      <h3>{node.key}</h3>
      <div className="wf-muted">{node.job_name ?? node.job_id}</div>
      {(node.hold_until_fresh || node.trigger_rule !== 'all_success' || mine.some((e) => e.to === node.key)) && (
        <div className="wf-note" data-testid="hold-summary">
          {holdSummary(node.key, edges, node.trigger_rule, node.hold_until_fresh)}
        </div>
      )}
      <label>
        Trigger rule
        <select
          className="sk-input"
          value={node.trigger_rule}
          disabled={readOnly}
          onChange={(e) => onChange({ trigger_rule: e.target.value as TriggerRule })}
        >
          {TRIGGER_RULES.map((r) => (
            <option key={r} value={r}>
              {r}
            </option>
          ))}
        </select>
      </label>
      <label className="wf-check">
        <input type="checkbox" checked={node.hold_until_fresh} disabled={readOnly} onChange={(e) => onChange({ hold_until_fresh: e.target.checked })} />
        Hold until upstream is fresh
      </label>
      <h4>Edges</h4>
      <ul>
        {mine.map((e) => (
          <li key={`${e.from}>${e.to}`}>
            <code>
              {e.from} {'→'} {e.to}
            </code>
            {!readOnly && (
              <button type="button" className="sk-btn" aria-label={`Remove edge ${e.from} to ${e.to}`} onClick={() => onRemoveEdge(e)}>
                x
              </button>
            )}
          </li>
        ))}
        {mine.length === 0 && <li className="wf-muted">No edges</li>}
      </ul>
      {!readOnly && (
        <button type="button" className="sk-btn sk-btn-danger" onClick={onRemove}>
          Remove node
        </button>
      )}
    </aside>
  );
}

function RunsTab({ dagId }: { dagId: string }) {
  const nav = useNavigate();
  const runs = useDagRuns(dagId);
  const sorted = [...(runs.data?.items ?? [])].sort((a, b) => Date.parse(b.started_at ?? '') - Date.parse(a.started_at ?? '') || 0);
  const columns: Column<DagRunRow & Record<string, unknown>>[] = [
    { key: 'state', label: 'State', render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'version', label: 'Version', type: 'number' },
    { key: 'trigger', label: 'Trigger' },
    { key: 'started_at', label: 'Started', render: (v) => (v ? <RelativeTime value={String(v)} /> : '') },
    { key: 'duration_s', label: 'Duration', type: 'duration' },
    { key: 'failed_nodes', label: 'Failed', type: 'number' },
    { key: 'held_nodes', label: 'Held', type: 'number' },
  ];
  if (runs.isLoading) return <Spinner />;
  if (runs.error) return <ErrorState error={runs.error} />;
  return (
    <DataTable
      columns={columns}
      rows={sorted as (DagRunRow & Record<string, unknown>)[]}
      onRowClick={(r) => nav(`/workflows/dags/${dagId}/runs/${r.run_id}`)}
      csvName={false}
      emptyText="No runs yet"
    />
  );
}

export function DagEditor() {
  const { id } = useParams();
  const isNew = id === 'new';
  const dagId = isNew ? undefined : id;
  const nav = useNavigate();
  const toast = useToast();
  const dag = useDag(dagId);
  const versions = useDagVersions(dagId);
  const jobs = useJobs();
  const save = useSaveDag(dagId);
  const run = useRunDag(dagId);

  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [maxParallel, setMaxParallel] = useState(4);
  const [nodes, setNodes] = useState<DagNodeSpec[]>([]);
  const [edges, setEdges] = useState<DagEdgeSpec[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [drawer, setDrawer] = useState(false);

  const jobList = useMemo(() => jobs.data?.items ?? [], [jobs.data]);
  const jobName = useMemo(() => new Map(jobList.map((j) => [j.id, j.name])), [jobList]);

  const load = useCallback((d: { name?: string; description?: string | null; max_parallel?: number; nodes: DagNodeSpec[]; edges: DagEdgeSpec[] }) => {
    if (d.name != null) setName(d.name);
    setDescription(d.description ?? '');
    if (d.max_parallel) setMaxParallel(d.max_parallel);
    setNodes(d.nodes.map((n) => ({ ...n })));
    setEdges(d.edges.map((e) => ({ ...e })));
  }, []);

  useEffect(() => {
    if (dag.data) {
      load(dag.data);
      setDirty(false);
      setMessage(null);
    }
  }, [dag.data, load]);

  const readOnly = !!dag.data?.generated;
  const withNames = useMemo(() => nodes.map((n) => ({ ...n, job_name: n.job_name ?? jobName.get(n.job_id) })), [nodes, jobName]);

  const addJob = (j: JobRow) => {
    setNodes((ns) => [
      ...ns,
      { key: uniqueKey(j.name, new Set(ns.map((n) => n.key))), job_id: j.id, job_version: null, trigger_rule: 'all_success', hold_until_fresh: false, job_name: j.name },
    ]);
    setDirty(true);
    setMessage(null);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    if (readOnly) return;
    const jid = e.dataTransfer.getData(DRAG_TYPE);
    const j = jobList.find((x) => x.id === jid);
    if (j) addJob(j);
  };
  const connect = (from: string, to: string) => {
    if (readOnly) return;
    if (edges.some((e) => e.from === from && e.to === to)) {
      setMessage(`Edge ${from} → ${to} already exists.`);
      return;
    }
    const cyc = wouldCycle(edges, from, to);
    if (cyc) {
      setMessage(`Cycle blocked: ${cyc.join(' → ')}. A DAG cannot contain a cycle.`);
      return;
    }
    setEdges((es) => [...es, { from, to }]);
    setDirty(true);
    setMessage(null);
  };
  const patchNode = (key: string, patch: Partial<DagNodeSpec>) => {
    setNodes((ns) => ns.map((n) => (n.key === key ? { ...n, ...patch } : n)));
    setDirty(true);
  };
  const removeNode = (key: string) => {
    setNodes((ns) => ns.filter((n) => n.key !== key));
    setEdges((es) => es.filter((e) => e.from !== key && e.to !== key));
    setSelected(null);
    setDirty(true);
  };
  const removeEdge = (e: DagEdgeSpec) => {
    setEdges((es) => es.filter((x) => !(x.from === e.from && x.to === e.to)));
    setDirty(true);
  };

  const doSave = async () => {
    if (!name.trim()) {
      setMessage('Name is required.');
      return;
    }
    if (nodes.length === 0) {
      setMessage('Add at least one job.');
      return;
    }
    try {
      const saved = await save.mutateAsync({
        name: name.trim(),
        description: description || null,
        max_parallel: maxParallel,
        nodes,
        edges,
      });
      setDirty(false);
      setMessage(null);
      toast.success(isNew ? 'DAG created' : `Saved as version ${saved.version ?? saved.current_version}`);
      if (isNew) nav(`/workflows/dags/${saved.id}`, { replace: true });
    } catch (e) {
      setMessage(errorMessage(e));
    }
  };
  const doRun = async () => {
    try {
      const r = await run.mutateAsync();
      nav(`/workflows/dags/${dagId}/runs/${r.run_id}`);
    } catch (e) {
      setMessage(errorMessage(e));
    }
  };

  if (!isNew && dag.isLoading) return <Spinner />;
  if (!isNew && dag.error) return <ErrorState error={dag.error} />;

  const sel = nodes.find((n) => n.key === selected);
  const historyPanels = getFeaturePanels('workflow.history');
  const verCols: Column<DagVersion & Record<string, unknown>>[] = [
    { key: 'version', label: 'Version', type: 'number' },
    { key: 'created_by', label: 'By' },
    { key: 'created_at', label: 'Created', render: (v) => <RelativeTime value={String(v)} /> },
    { key: 'nodes', label: 'Nodes', render: (v) => String((v as unknown[]).length) },
    {
      key: 'load',
      label: '',
      render: (_v, r) => (
        <button
          type="button"
          className="sk-btn"
          disabled={readOnly}
          onClick={() => {
            load(r);
            setDirty(true);
            setDrawer(false);
          }}
        >
          Load
        </button>
      ),
    },
  ];

  const graph = (
    <div className="wf-editor">
      <Palette jobs={jobList} disabled={readOnly} onAdd={addJob} />
      <div className="wf-canvas" onDragOver={(e) => e.preventDefault()} onDrop={onDrop} data-testid="canvas">
        {nodes.length === 0 ? (
          <div className="wf-drop-hint">Drag jobs here, or click + in the palette</div>
        ) : (
          <DagView
            nodes={withNames.map((n) => ({ id: n.key, label: n.key, kind: n.job_name ? ellipsize(n.job_name, 26) : undefined, badges: n.hold_until_fresh ? ['hold'] : [n.trigger_rule] }))}
            edges={edges.map((e) => ({ source: e.from, target: e.to }))}
            editable={!readOnly}
            onConnect={connect}
            onNodeClick={setSelected}
            highlight={selected ? new Set([selected]) : undefined}
            height={460}
          />
        )}
      </div>
      <Inspector
        node={sel ? withNames.find((n) => n.key === sel.key) : undefined}
        edges={edges}
        readOnly={readOnly}
        onChange={(p) => sel && patchNode(sel.key, p)}
        onRemove={() => sel && removeNode(sel.key)}
        onRemoveEdge={removeEdge}
      />
    </div>
  );

  const tabs = [
    { id: 'graph', label: 'Graph', content: graph },
    ...(dagId ? [{ id: 'runs', label: 'Runs', content: <RunsTab dagId={dagId} /> }] : []),
    ...(dagId && historyPanels.length > 0
      ? [
          {
            id: 'history',
            label: 'History',
            content: (
              <div>
                {historyPanels.map((p) => (
                  <p.Component key={p.id} dagId={dagId} dag={dag.data} />
                ))}
              </div>
            ),
          },
        ]
      : []),
  ];

  return (
    <div className="wf-page">
      <PageHeader
        title={isNew ? 'New DAG' : name || 'DAG'}
        subtitle={dag.data ? `version ${dag.data.current_version}${dirty ? ' (unsaved changes)' : ''}` : undefined}
        actions={
          <>
            {dagId && (
              <button type="button" className="sk-btn" onClick={() => setDrawer(true)}>
                Versions
              </button>
            )}
            {dagId && (
              <button type="button" className="sk-btn" disabled={run.isPending || dirty} title={dirty ? 'Save first' : undefined} onClick={() => void doRun()}>
                Run
              </button>
            )}
            <button type="button" className="sk-btn sk-btn-primary" disabled={readOnly || save.isPending || (!dirty && !isNew)} onClick={() => void doSave()}>
              Save
            </button>
          </>
        }
      />
      {readOnly && (
        <div className="wf-note" role="note">
          This DAG is generated{dag.data?.generated_by ? ` by ${dag.data.generated_by}` : ''} and is read-only.
        </div>
      )}
      {message && (
        <div className="wf-error" role="alert">
          {message}
        </div>
      )}
      <div className="wf-meta">
        <label>
          Name
          <input
            className="sk-input"
            value={name}
            disabled={readOnly || !isNew}
            onChange={(e) => {
              setName(e.target.value);
              setDirty(true);
            }}
          />
        </label>
        <label>
          Description
          <input
            className="sk-input"
            value={description}
            disabled={readOnly}
            onChange={(e) => {
              setDescription(e.target.value);
              setDirty(true);
            }}
          />
        </label>
        <label>
          Max parallel
          <input
            className="sk-input"
            type="number"
            min={1}
            value={maxParallel}
            disabled={readOnly}
            onChange={(e) => {
              setMaxParallel(Math.max(1, Number(e.target.value) || 1));
              setDirty(true);
            }}
          />
        </label>
      </div>
      <Tabs tabs={tabs} />
      <Drawer open={drawer} onClose={() => setDrawer(false)} title="Versions">
        {versions.isLoading && <Spinner />}
        {versions.data && (
          <DataTable columns={verCols} rows={versions.data.items as (DagVersion & Record<string, unknown>)[]} csvName={false} />
        )}
      </Drawer>
    </div>
  );
}

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Page from './Page';
import mod from './index';
import { findCycle, uniqueKey, waitingOn, wouldCycle } from './graph';
import { findCollisions } from '../../shell/routes';
import { registerFeaturePanel } from '../../shell/extensions';

vi.mock('../../shell/components/monaco', () => ({
  MonacoSql: () => null,
  SqlBlock: () => null,
  SqlDiff: () => null,
}));
// reactflow needs real layout; replace the canvas with a button-driven stand-in.
vi.mock('../../shell/components/DagView', () => ({
  DagView: ({
    nodes,
    edges,
    onNodeClick,
    onConnect,
    editable,
  }: {
    nodes: { id: string; state?: string }[];
    edges: unknown[];
    onNodeClick?: (id: string) => void;
    onConnect?: (a: string, b: string) => void;
    editable?: boolean;
  }) => (
    <div data-testid="dagview" data-editable={String(!!editable)} data-edges={edges.length}>
      {nodes.map((n) => (
        <button key={n.id} data-state={n.state} onClick={() => onNodeClick?.(n.id)}>
          node:{n.id}
        </button>
      ))}
      {nodes.length >= 2 && (
        <>
          <button onClick={() => onConnect?.(nodes[0].id, nodes[1].id)}>connect-fwd</button>
          <button onClick={() => onConnect?.(nodes[1].id, nodes[0].id)}>connect-back</button>
        </>
      )}
    </div>
  ),
  layoutDag: () => ({}),
}));

type Call = { method: string; path: string; body: unknown };
const calls: Call[] = [];
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });

const jobs = [
  { id: 'j1', name: 'extract', team: null },
  { id: 'j2', name: 'load', team: null },
];
const nodeSpec = (key: string, job_id: string) => ({ key, job_id, job_version: null, trigger_rule: 'all_success', hold_until_fresh: false });
const dag = {
  id: 'd1',
  name: 'nightly',
  owner: 'ana',
  team: 'growth',
  description: null,
  current_version: 2,
  max_parallel: 4,
  generated: false,
  nodes: [nodeSpec('A', 'j1'), nodeSpec('B', 'j2')],
  edges: [{ from: 'A', to: 'B' }],
};
const versions = [
  { dag_id: 'd1', version: 2, nodes: dag.nodes, edges: dag.edges, created_by: 'ana', created_at: '2026-12-02T00:00:00Z' },
  { dag_id: 'd1', version: 1, nodes: [dag.nodes[0]], edges: [], created_by: 'ana', created_at: '2026-12-01T00:00:00Z' },
];
let runState: 'held' | 'failed' | 'running' = 'held';
const nodeRuns = () =>
  runState === 'held'
    ? [
        { node_key: 'A', job_id: 'j1', job_name: 'extract', state: 'running', job_run_id: 'jr1', hold_reason: null, started_at: '2026-12-02T00:00:00Z', finished_at: null },
        { node_key: 'B', job_id: 'j2', job_name: 'load', state: 'held', job_run_id: null, hold_reason: 'held: upstream A (extract) failed in run r1: boom', started_at: null, finished_at: null },
      ]
    : [
        { node_key: 'A', job_id: 'j1', job_name: 'extract', state: runState === 'failed' ? 'failed' : 'running', job_run_id: 'jr1', hold_reason: null, error: 'boom', started_at: '2026-12-02T00:00:00Z', finished_at: '2026-12-02T00:00:05Z' },
        { node_key: 'B', job_id: 'j2', job_name: 'load', state: runState === 'failed' ? 'upstream_failed' : 'pending', job_run_id: null, hold_reason: null, started_at: null, finished_at: null },
      ];
const runDetail = () => ({
  run_id: 'r1',
  dag_id: 'd1',
  dag_name: 'nightly',
  version: 2,
  state: runState === 'running' ? 'running' : runState === 'held' ? 'held' : 'failed',
  trigger: 'manual',
  started_at: '2026-12-02T00:00:00Z',
  finished_at: null,
  duration_s: 5,
  failed_nodes: 1,
  held_nodes: 0,
  nodes: nodeRuns(),
});

let features: { id: string; status: string }[] = [];
const routes: { method: string; re: RegExp; handle: (b: unknown) => Response }[] = [
  { method: 'GET', re: /^\/api\/v1\/features$/, handle: () => json(features) },
  { method: 'GET', re: /^\/api\/v1\/dags\/dags$/, handle: () => json({ items: [{ ...dag, last_state: 'succeeded' }, { ...dag, id: 'd2', name: 'gen_dag', generated: true }], total: 2 }) },
  { method: 'GET', re: /^\/api\/v1\/schedules\/schedules$/, handle: () => json({ items: [{ id: 's1', target_id: 'd1', cron: '0 2 * * *', enabled: true }], total: 1 }) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/jobs$/, handle: () => json({ items: jobs, total: 2 }) },
  { method: 'GET', re: /^\/api\/v1\/dags\/dags\/d1$/, handle: () => json(dag) },
  { method: 'GET', re: /^\/api\/v1\/dags\/dags\/d2$/, handle: () => json({ ...dag, id: 'd2', generated: true, generated_by: 'import_sql' }) },
  { method: 'GET', re: /^\/api\/v1\/dags\/dags\/d1\/versions$/, handle: () => json({ items: versions, total: 2 }) },
  { method: 'GET', re: /^\/api\/v1\/dags\/runs$/, handle: () => json({ items: [], total: 0 }) },
  { method: 'GET', re: /^\/api\/v1\/dags\/runs\/r1$/, handle: () => json(runDetail()) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/runs\/jr1$/, handle: () => json({ statements: [{ idx: 0, trino_query_id: 'q123', state: 'failed', error: 'boom' }] }) },
  { method: 'POST', re: /^\/api\/v1\/dags\/dags$/, handle: () => json({ ...dag, id: 'd9', current_version: 1 }, 201) },
  { method: 'PUT', re: /^\/api\/v1\/dags\/dags\/d1$/, handle: () => json({ ...dag, current_version: 3, version: 3 }) },
  { method: 'POST', re: /^\/api\/v1\/dags\/runs\/r1\/retry_failed$/, handle: () => { runState = 'running'; return json({ retried: ['A', 'B'] }); } },
  { method: 'POST', re: /^\/api\/v1\/dags\/dags\/d1\/run$/, handle: () => json({ run_id: 'r2' }, 202) },
  { method: 'GET', re: /^\/api\/v1\/dag_edge_inference\/suggestions$/, handle: () => json({ items: [{ from: 'A', to: 'B', confidence: 4 }], total: 1 }) },
];

beforeEach(() => {
  calls.length = 0;
  runState = 'held';
  features = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = new URL(String(input), 'http://localhost');
      const method = (init?.method ?? 'GET').toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, path: u.pathname + u.search, body });
      const r = routes.find((x) => x.method === method && x.re.test(u.pathname));
      return r ? r.handle(body) : json({ detail: 'not found' }, 404);
    }),
  );
});

function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}
function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/workflows/dags/*" element={<Page />} />
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
const sent = (method: string, path: string) => calls.filter((c) => c.method === method && c.path === path);

describe('graph helpers', () => {
  it('detects cycles and builds unique keys', () => {
    const edges = [{ from: 'a', to: 'b' }, { from: 'b', to: 'c' }];
    expect(wouldCycle(edges, 'c', 'a')).toEqual(['c', 'a', 'b', 'c']);
    expect(wouldCycle(edges, 'a', 'c')).toBeNull();
    expect(wouldCycle(edges, 'a', 'a')).toEqual(['a', 'a']);
    expect(findCycle(['a', 'b'], [{ from: 'a', to: 'b' }, { from: 'b', to: 'a' }])).not.toBeNull();
    expect(uniqueKey('my job', new Set(['my_job']))).toBe('my_job_2');
    expect(waitingOn([{ from: 'A', to: 'B' }], { A: 'running', B: 'pending' })).toEqual(['A']);
    expect(waitingOn([{ from: 'A', to: 'B' }], { A: 'succeeded', B: 'pending' })).toEqual([]);
  });
});

describe('module', () => {
  it('registers under Workflows without collisions', () => {
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/dags/*');
    expect(findCollisions([mod, { id: 'x', path: 'workflows/:team' }])).toEqual([]);
  });
});

describe('DAG list', () => {
  it('shows last run, schedule and generated badge', async () => {
    renderAt('/workflows/dags');
    expect(await screen.findByText('nightly')).toBeTruthy();
    expect(screen.getByText('0 2 * * *')).toBeTruthy();
    expect(screen.getByText('gen_dag')).toBeTruthy();
    expect(screen.getByText('generated')).toBeTruthy();
    expect(screen.getByText('succeeded')).toBeTruthy();
  });
});

describe('DAG editor', () => {
  it('adds jobs, blocks cycles, and saves a new DAG', async () => {
    renderAt('/workflows/dags/new');
    fireEvent.click(await screen.findByLabelText('Add extract'));
    fireEvent.click(screen.getByLabelText('Add load'));
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'fresh' } });
    fireEvent.click(await screen.findByText('connect-fwd'));
    expect(screen.getByTestId('dagview').getAttribute('data-edges')).toBe('1');
    fireEvent.click(screen.getByText('connect-back'));
    expect((await screen.findByRole('alert')).textContent).toMatch(/Cycle blocked: load → extract → load/);
    expect(screen.getByTestId('dagview').getAttribute('data-edges')).toBe('1');
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(sent('POST', '/api/v1/dags/dags')).toHaveLength(1));
    const body = sent('POST', '/api/v1/dags/dags')[0].body as { name: string; nodes: { key: string; job_id: string }[]; edges: unknown[] };
    expect(body.name).toBe('fresh');
    expect(body.nodes.map((n) => n.key)).toEqual(['extract', 'load']);
    expect(body.edges).toEqual([{ from: 'extract', to: 'load' }]);
  });

  it('accepts a job dropped on the canvas', async () => {
    renderAt('/workflows/dags/new');
    await screen.findByLabelText('Add extract');
    fireEvent.drop(screen.getByTestId('canvas'), { dataTransfer: { getData: () => 'j2' } });
    expect(await screen.findByText('node:load')).toBeTruthy();
  });

  it('edits an existing DAG, saves a new version via PUT and edits the inspector', async () => {
    renderAt('/workflows/dags/d1');
    fireEvent.click(await screen.findByText('node:B'));
    fireEvent.change(screen.getByLabelText('Trigger rule'), { target: { value: 'all_done' } });
    fireEvent.click(screen.getByLabelText('Hold until upstream is fresh'));
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(sent('PUT', '/api/v1/dags/dags/d1')).toHaveLength(1));
    const body = sent('PUT', '/api/v1/dags/dags/d1')[0].body as { nodes: { key: string; trigger_rule: string; hold_until_fresh: boolean }[] };
    const b = body.nodes.find((n) => n.key === 'B');
    expect(b?.trigger_rule).toBe('all_done');
    expect(b?.hold_until_fresh).toBe(true);
  });

  it('lists versions in the drawer', async () => {
    renderAt('/workflows/dags/d1');
    fireEvent.click(await screen.findByText('Versions'));
    expect(await screen.findAllByText('Load')).toHaveLength(2);
  });

  it('renders generated DAGs read-only', async () => {
    renderAt('/workflows/dags/d2');
    expect(await screen.findByRole('note')).toBeTruthy();
    expect((screen.getByText('Save') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('dagview').getAttribute('data-editable')).toBe('false');
    expect((screen.getByLabelText('Add extract') as HTMLButtonElement).disabled).toBe(true);
  });

  it('renders workflow.history panels in a History tab', async () => {
    registerFeaturePanel('workflow.history', { id: 'hist', Component: () => <div>history-panel</div> });
    renderAt('/workflows/dags/d1');
    fireEvent.click(await screen.findByText('History'));
    expect(await screen.findByText('history-panel')).toBeTruthy();
  });
});

describe('run view', () => {
  it('shows hold reason and waiting banner, node detail with query links', async () => {
    renderAt('/workflows/dags/d1/runs/r1');
    expect((await screen.findByTestId('waiting-banner')).textContent).toBe('waiting on: A');
    expect(screen.getAllByText(/held: upstream A \(extract\) failed/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText('node:A'));
    const link = await screen.findByText('q123');
    expect(link.getAttribute('href')).toBe('/insights/queries/q123');
  });

  it('retry failed re-fetches the run', async () => {
    runState = 'failed';
    renderAt('/workflows/dags/d1/runs/r1');
    const btn = (await screen.findByText('Retry failed')) as HTMLButtonElement;
    await waitFor(() => expect(btn.disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(sent('POST', '/api/v1/dags/runs/r1/retry_failed')).toHaveLength(1));
    await waitFor(() => expect(screen.getByText('node:A').getAttribute('data-state')).toBe('running'));
  });

  it('shows suggested dependencies only when dag_edge_inference is installed', async () => {
    renderAt('/workflows/dags/d1/runs/r1');
    await screen.findByText('Retry failed');
    expect(screen.queryByText('Suggested dependencies')).toBeNull();
  });

  it('shows and accepts suggestions when installed', async () => {
    features = [{ id: 'dag_edge_inference', status: 'ok' }];
    routes.push({ method: 'POST', re: /^\/api\/v1\/dag_edge_inference\/accept$/, handle: () => json({ ok: true }) });
    renderAt('/workflows/dags/d1/runs/r1');
    fireEvent.click(await screen.findByText('Accept'));
    await waitFor(() => expect(sent('POST', '/api/v1/dag_edge_inference/accept')[0].body).toEqual({ dag_id: 'd1', from: 'A', to: 'B' }));
  });

  it('switches to the Gantt tab', async () => {
    renderAt('/workflows/dags/d1/runs/r1');
    fireEvent.click(await screen.findByText('Gantt'));
    expect(await screen.findByTestId('gantt-bar-A')).toBeTruthy();
  });
});

import { ellipsize, ganttLayout, holdSummary, queryIdFrom, toneState, topoOrder } from './graph';

describe('run view helpers', () => {
  it('orders topologically', () => {
    expect(topoOrder(['c', 'a', 'b'], [{ from: 'a', to: 'b' }, { from: 'b', to: 'c' }])).toEqual(['a', 'b', 'c']);
  });
  it('summarises holds in plain language', () => {
    const s = holdSummary('k', [{ from: 'a', to: 'k' }, { from: 'b', to: 'k' }], 'all_success', false);
    expect(s).toContain('Waits for 2 upstreams');
    expect(s).toContain('held if any fails');
  });
  it('extracts a trino query id and maps tones', () => {
    expect(queryIdFrom('boom 20261219_164054_30984_md2rp bad')).toBe('20261219_164054_30984_md2rp');
    expect(queryIdFrom('nothing')).toBeNull();
    expect(toneState('held')).toBe('WARNING');
    expect(ellipsize('abcdefghij', 5)).toBe('abcd…');
  });
  it('collapses long idle gaps so short bars stay visible', () => {
    const t0 = 0;
    const l = ganttLayout([
      { id: 'a', start: t0, end: t0 + 2000 },
      { id: 'b', start: t0 + 12 * 60000, end: t0 + 12 * 60000 + 1000 },
    ]);
    expect(l.breaks).toHaveLength(1);
    expect(l.bars[0].width).toBeGreaterThan(3);
    expect(l.bars[1].left + l.bars[1].width).toBeLessThanOrEqual(100.01);
    expect(l.ticks).toHaveLength(6);
  });
});

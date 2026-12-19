import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import JobsPage from './JobsPage';
import mod from './index';
import { statementsToText } from './shared';
import { findCollisions } from '../../shell/routes';

// Monaco needs a browser editor; swap in plain textareas so the flows can be driven in jsdom.
vi.mock('../../shell/components/monaco', () => ({
  MonacoSql: ({ value, onChange, readOnly }: { value: string; onChange?: (v: string) => void; readOnly?: boolean }) => (
    <textarea aria-label="sql" value={value} readOnly={readOnly} onChange={(e) => onChange?.(e.target.value)} />
  ),
  SqlBlock: ({ sql }: { sql: string }) => <pre>{sql}</pre>,
  SqlDiff: ({ original, modified }: { original: string; modified: string }) => (
    <pre data-testid="diff">{`${original}\n=>\n${modified}`}</pre>
  ),
}));

type Call = { method: string; path: string; body: unknown };
const calls: Call[] = [];

const job = {
  id: 'j1',
  name: 'orders_daily',
  owner: 'ana',
  team: 'growth',
  description: null,
  enabled: true,
  retries: 1,
  retry_backoff_s: 30,
  timeout_s: 3600,
  catalog: 'iceberg',
  schema_name: 'scratch_jobs',
  current_version: 2,
  labels: {},
  generated: false,
  created_at: '2026-12-01T00:00:00Z',
  last_run_state: 'succeeded',
};
const v1 = {
  job_id: 'j1',
  version: 1,
  statements: [{ kind: 'sql', sql: 'select 1' }],
  params: {},
  session: {},
  created_by: 'ana',
  created_at: '2026-12-01T00:00:00Z',
};
const v2 = { ...v1, version: 2, statements: [{ kind: 'sql', sql: 'select 2' }] };
const run = {
  run_id: 'r1',
  job_id: 'j1',
  job_name: 'orders_daily',
  team: 'growth',
  generated: false,
  version: 2,
  trigger: 'manual',
  state: 'failed',
  attempt: 1,
  run_as: 'ana',
  queued_at: '2026-12-01T00:00:00Z',
  started_at: '2026-12-01T00:00:01Z',
  finished_at: '2026-12-01T00:00:09Z',
  duration_s: 8,
  error: 'statement 2 failed',
  outputs: ['iceberg.scratch_jobs.t'],
  statements: [
    { idx: 0, trino_query_id: '20261201_000001_abc', state: 'succeeded', started_at: '2026-12-01T00:00:01Z', finished_at: '2026-12-01T00:00:04Z', rows: 3, result: null, error: null },
    { idx: 1, trino_query_id: '20261201_000002_def', state: 'failed', started_at: '2026-12-01T00:00:04Z', finished_at: '2026-12-01T00:00:09Z', rows: null, result: null, error: 'boom' },
  ],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const routes: { method: string; re: RegExp; handle: (body: unknown) => Response }[] = [
  { method: 'GET', re: /^\/api\/v1\/features$/, handle: () => json([]) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/jobs$/, handle: () => json({ items: [job], total: 1 }) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/jobs\/j1$/, handle: () => json(job) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/jobs\/j1\/versions$/, handle: () => json({ items: [v1, v2], total: 2 }) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/jobs\/j1\/versions\/1$/, handle: () => json(v1) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/jobs\/j1\/versions\/2$/, handle: () => json(v2) },
  { method: 'POST', re: /^\/api\/v1\/jobs\/jobs$/, handle: () => json({ ...job, id: 'j2', name: 'new_job' }) },
  { method: 'PUT', re: /^\/api\/v1\/jobs\/jobs\/j1$/, handle: () => json({ ...job, current_version: 3 }) },
  { method: 'POST', re: /^\/api\/v1\/jobs\/jobs\/j1\/rollback$/, handle: () => json({ ...job, current_version: 3 }) },
  { method: 'POST', re: /^\/api\/v1\/jobs\/jobs\/j1\/run$/, handle: () => json({ ...run, state: 'queued', run_id: 'r1' }) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/runs$/, handle: () => json({ items: [run], total: 1 }) },
  { method: 'GET', re: /^\/api\/v1\/jobs\/runs\/r1$/, handle: () => json(run) },
];

beforeEach(() => {
  calls.length = 0;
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
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname}</div>;
}

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrap = (children: ReactNode) => (
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        {children}
        <Where />
      </MemoryRouter>
    </QueryClientProvider>
  );
  return render(wrap(<Routes><Route path="/workflows/jobs/*" element={<JobsPage />} /></Routes>));
}

const posted = (path: string) => calls.filter((c) => c.method !== 'GET' && c.path === path);

describe('jobs feature module', () => {
  it('registers under Workflows and does not collide with shell routes', () => {
    expect(mod.id).toBe('jobs');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/jobs/*');
    expect(findCollisions([mod, { id: 'x', path: 'workflows/:team' }])).toEqual([]);
  });

  it('serializes statements for diffs', () => {
    expect(statementsToText([{ kind: 'sql', sql: 'select 1' }, { kind: 'action', action: 'refresh', args: { a: 1 } }])).toContain(
      'CALL refresh({"a":1})',
    );
  });

  it('lists jobs from the API', async () => {
    renderAt('/workflows/jobs');
    expect(await screen.findByText('orders_daily')).toBeInTheDocument();
    expect(screen.getByText('growth')).toBeInTheDocument();
  });

  it('creates a job with statements and navigates to it', async () => {
    renderAt('/workflows/jobs/new');
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'new_job' } });
    fireEvent.change(screen.getByLabelText('sql'), { target: { value: 'create table x as select 1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create job' }));
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/workflows/jobs/j2'));
    const [post] = posted('/api/v1/jobs/jobs');
    expect(post.body).toMatchObject({ name: 'new_job', statements: [{ kind: 'sql', sql: 'create table x as select 1' }], retries: 1 });
  });

  it('validates before posting', async () => {
    renderAt('/workflows/jobs/new');
    fireEvent.click(screen.getByRole('button', { name: 'Create job' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Name is required');
    expect(posted('/api/v1/jobs/jobs')).toHaveLength(0);
  });

  it('edits a job and saves a new version (PUT)', async () => {
    renderAt('/workflows/jobs/j1');
    const sql = await screen.findByDisplayValue('select 2');
    fireEvent.change(sql, { target: { value: 'select 42' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save as new version' }));
    await waitFor(() => expect(posted('/api/v1/jobs/jobs/j1')).toHaveLength(1));
    expect(posted('/api/v1/jobs/jobs/j1')[0].body).toMatchObject({ statements: [{ kind: 'sql', sql: 'select 42' }] });
  });

  it('rolls back from the versions drawer after confirmation', async () => {
    renderAt('/workflows/jobs/j1');
    await screen.findByDisplayValue('select 2');
    fireEvent.click(screen.getByRole('tab', { name: 'Versions' }));
    fireEvent.click(await screen.findByText('v1'));
    expect(await screen.findByTestId('diff')).toHaveTextContent('select 1');
    fireEvent.click(screen.getByRole('button', { name: 'Roll back to v1' }));
    const dialog = await screen.findByRole('dialog', { name: 'Roll back orders_daily to v1?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Roll back' }));
    await waitFor(() => expect(posted('/api/v1/jobs/jobs/j1/rollback')).toHaveLength(1));
    expect(posted('/api/v1/jobs/jobs/j1/rollback')[0].body).toEqual({ version: 1 });
  });

  it('runs a job now and opens the run detail', async () => {
    renderAt('/workflows/jobs/j1');
    await screen.findByDisplayValue('select 2');
    const runButtons = screen.getAllByRole('button', { name: 'Run now' });
    fireEvent.click(runButtons[0]);
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Run now' }));
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/workflows/jobs/runs/r1'));
    expect(posted('/api/v1/jobs/jobs/j1/run')[0].body).toEqual({ params: {} });
  });

  it('shows the run detail with statement timeline, query links and errors', async () => {
    renderAt('/workflows/jobs/runs/r1');
    expect(await screen.findByText('statement 2 failed')).toBeInTheDocument();
    expect(screen.getByText('Statement timeline')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: '20261201_000001_abc' });
    expect(link).toHaveAttribute('href', '/insights/queries/20261201_000001_abc');
    expect(screen.getByText('boom')).toBeInTheDocument();
    // Terminal run: no cancel action.
    expect(screen.queryByRole('button', { name: 'Cancel run' })).toBeNull();
  });

  it('lists runs across jobs', async () => {
    renderAt('/workflows/jobs/runs');
    expect(await screen.findByText('orders_daily')).toBeInTheDocument();
    expect(calls.some((c) => c.path.startsWith('/api/v1/jobs/runs'))).toBe(true);
  });
});

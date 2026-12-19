import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import DbtImportPage from './DbtImportPage';
import mod from './index';
import { buildOptions, dagGraph, parseOverrides } from './lib';
import type { PreviewResult } from './api';

vi.mock('../../shell/components/DagView', () => ({
  DagView: ({ nodes, edges }: { nodes: { id: string }[]; edges: unknown[] }) => (
    <div data-testid="dagview">{nodes.length} nodes {edges.length} edges</div>
  ),
}));

const preview: PreviewResult = {
  project: 'jaffle',
  schema_version: 'v12',
  dag_name: 'dbt_jaffle',
  nodes: [
    { key: 'stg_orders', unique_id: 'model.jaffle.stg_orders', name: 'stg_orders', resource_type: 'model', materialization: 'view', action: 'job', fqn: 'iceberg.analytics.stg_orders', job_name: 'dbt.jaffle.stg_orders', severity: null, depends_on: [], flags: [] },
    { key: 'orders', unique_id: 'model.jaffle.orders', name: 'orders', resource_type: 'model', materialization: 'table', action: 'mv', fqn: 'iceberg.analytics.orders', job_name: 'mv.iceberg.analytics.orders', severity: null, depends_on: ['stg_orders'], flags: [] },
    { key: 'unique_orders', unique_id: 'test.jaffle.unique_orders', name: 'unique_orders', resource_type: 'test', materialization: 'test', action: 'check', fqn: null, job_name: 'dbt.jaffle.test.unique_orders', severity: 'warn', depends_on: ['orders'], flags: [] },
  ],
  edges: [{ from: 'stg_orders', to: 'orders' }, { from: 'orders', to: 'unique_orders' }],
  dag: {
    nodes: [
      { key: 'stg_orders', job_name: 'dbt.jaffle.stg_orders', action: 'job' },
      { key: 'orders', job_name: 'mv.iceberg.analytics.orders', action: 'mv' },
      { key: 'unique_orders', job_name: 'dbt.jaffle.test.unique_orders', action: 'check' },
    ],
    edges: [{ from: 'stg_orders', to: 'orders' }, { from: 'orders', to: 'unique_orders' }],
  },
  summary: { nodes: 3, managed_mvs: 1, jobs: 2, dag_nodes: 3, dag_edges: 2, warnings: 0 },
  warnings: ['something to know'],
  conflicts: [],
};

type Call = { method: string; path: string; body: Record<string, unknown> | undefined };
const calls: Call[] = [];
let previewStatus = 200;
let conflicts: string[] = [];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

beforeEach(() => {
  calls.length = 0;
  previewStatus = 200;
  conflicts = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = new URL(String(input), 'http://localhost');
      const method = (init?.method ?? 'GET').toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, path: u.pathname, body });
      if (u.pathname === '/api/v1/import_dbt/preview') {
        if (previewStatus !== 200) return json({ detail: 'manifest is not compiled; run `dbt compile`' }, previewStatus);
        return json({ ...preview, conflicts });
      }
      if (u.pathname === '/api/v1/import_dbt/apply') {
        return json({ batch_id: 'b1', project: 'jaffle', dag_id: 'd1', dag_name: 'dbt_jaffle', created: { mvs: [{ id: 1, fqn: 'x' }], jobs: [{ id: 'j', name: 'n' }, { id: 'k', name: 'm' }], dag: [] }, summary: preview.summary, warnings: [] }, 201);
      }
      return json({ detail: 'nope' }, 404);
    }),
  );
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DbtImportPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('lib', () => {
  it('parses override lines', () => {
    expect(parseOverrides('analytics=iceberg.marts\n# c\n\nraw = lake.raw').map).toEqual({ analytics: 'iceberg.marts', raw: 'lake.raw' });
    expect(parseOverrides('nope').error).toMatch(/Bad override/);
  });
  it('builds options and the DAG graph', () => {
    const { options } = buildOptions({ overrides: 'a=b.c', catalog: ' x ', dag: '', team: '', tests: false });
    expect(options).toEqual({ include_tests: false, overrides: { a: 'b.c' }, default_catalog: 'x' });
    const g = dagGraph(preview);
    expect(g.nodes.map((n) => n.id)).toEqual(['stg_orders', 'orders', 'unique_orders']);
    expect(g.nodes[2].badges).toEqual(['warn']);
    expect(g.edges[0]).toEqual({ source: 'stg_orders', target: 'orders' });
  });
  it('registers under Workflows', () => {
    expect(mod.id).toBe('import_dbt');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/import/dbt');
  });
});

describe('DbtImportPage', () => {
  it('previews, shows mapping and DAG, then applies', async () => {
    renderPage();
    fireEvent.change(screen.getByLabelText('manifest json'), { target: { value: '{"nodes":{}}' } });
    fireEvent.click(screen.getByText('Preview import'));
    const table = await screen.findByTestId('dbt-mapping');
    expect(within(table).getByText('stg_orders')).toBeTruthy();
    expect(within(table).getByText('managed MV')).toBeTruthy();
    expect(screen.getByTestId('dagview').textContent).toContain('3 nodes 2 edges');
    expect(screen.getByText('something to know')).toBeTruthy();
    expect(calls[0].body).toMatchObject({ manifest: { nodes: {} }, include_tests: true });
    fireEvent.click(screen.getByText('Apply import'));
    await screen.findByTestId('dbt-result');
    expect(calls.at(-1)?.path).toBe('/api/v1/import_dbt/apply');
  });

  it('shows the 422 message for an uncompiled manifest', async () => {
    previewStatus = 422;
    renderPage();
    fireEvent.change(screen.getByLabelText('manifest json'), { target: { value: '{}' } });
    fireEvent.click(screen.getByText('Preview import'));
    expect((await screen.findByRole('alert')).textContent).toContain('dbt compile');
  });

  it('rejects invalid JSON locally and blocks apply on conflicts', async () => {
    renderPage();
    fireEvent.change(screen.getByLabelText('manifest json'), { target: { value: '{oops' } });
    fireEvent.click(screen.getByText('Preview import'));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('not valid JSON'));
    expect(calls.length).toBe(0);
    conflicts = ['DAG dbt_jaffle'];
    fireEvent.change(screen.getByLabelText('manifest json'), { target: { value: '{}' } });
    fireEvent.click(screen.getByText('Preview import'));
    await screen.findByTestId('dbt-mapping');
    expect((screen.getByText('Apply import') as HTMLButtonElement).disabled).toBe(true);
  });
});

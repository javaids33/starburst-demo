import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { vi } from 'vitest';
import type { ReactNode } from 'react';
import mod from '../index';
import { MvList } from '../MvList';
import { MvDetail } from '../MvDetail';
import { getEditorActions, registerFeaturePanel, resetExtensions } from '../../../shell/extensions';

const MV7 = {
  id: 7,
  catalog: 'iceberg',
  schema_name: 'sales',
  name: 'orders_mv',
  definition_sql: 'SELECT nationkey, count(*) FROM tpch.tiny.nation GROUP BY 1',
  refresh_mode: 'replace',
  incremental_key: null,
  owner: 'alice',
  team: 'analytics',
  description: 'Orders by nation',
  depends_on: ['tpch.tiny.nation'],
  live_version: 2,
  job_id: null,
  keep_versions: 2,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
};
const MV8 = { ...MV7, id: 8, name: 'daily_mv', owner: 'bob', refresh_mode: 'append_incremental', incremental_key: 'd' };

type Call = { method: string; path: string; body: unknown };

/** Routes by "METHOD /api/v1/path"; records every call. */
function stubApi(routes: Record<string, unknown>) {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = new URL(String(input), 'http://localhost');
      const method = init?.method ?? 'GET';
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, path: u.pathname, body });
      const key = `${method} ${u.pathname}`;
      if (!(key in routes)) return new Response(JSON.stringify({ detail: 'not found' }), { status: 404 });
      return new Response(JSON.stringify(routes[key]), { status: 200 });
    }),
  );
  return calls;
}

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

const baseRoutes = {
  'GET /api/v1/features': [{ id: 'managed_mv', title: 'MVs', status: 'ok' }],
  'GET /api/v1/managed_mv/mvs': { items: [MV7, MV8], total: 2 },
  'GET /api/v1/managed_mv/mvs/7': MV7,
  'GET /api/v1/managed_mv/mvs/8': MV8,
  'GET /api/v1/managed_mv/mvs/7/staleness': { stale: false, sources: [{ fqn: 'tpch.tiny.nation', stored: '1', head: '1' }] },
  'GET /api/v1/managed_mv/mvs/8/staleness': { stale: true, sources: [{ fqn: 'iceberg.sales.events', stored: '3', head: '5' }] },
  'GET /api/v1/managed_mv/mvs/7/refreshes': {
    items: [
      {
        refresh_id: 'r1',
        mv_id: 7,
        state: 'FINISHED',
        started_at: '2026-01-02T00:00:00Z',
        finished_at: '2026-01-02T00:00:20Z',
        rows_written: 25,
        physical_table: 'orders_mv__v2',
        error: null,
        job_run_id: 'run-1',
      },
    ],
    total: 1,
  },
  'POST /api/v1/managed_mv/mvs/7/refresh': { job_run_id: 'run-2' },
};

describe('managed MV module', () => {
  it('registers under Workflows with a wildcard path', () => {
    expect(mod.id).toBe('managed_mv');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/mvs/*');
  });
});

describe('managed MV list', () => {
  it('shows freshness badges and the stale flag per MV', async () => {
    stubApi(baseRoutes);
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <MvList />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByRole('link', { name: 'iceberg.sales.orders_mv' })).toHaveAttribute('href', '/workflows/mvs/7');
    await waitFor(() => expect(screen.getByText('STALE')).toBeInTheDocument());
    expect(screen.getByText('FRESH')).toBeInTheDocument();
    expect(screen.getByText('bob')).toBeInTheDocument();
  });

  it('filters rows by name', async () => {
    stubApi(baseRoutes);
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>
          <MvList />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByRole('link', { name: 'iceberg.sales.orders_mv' });
    await userEvent.type(screen.getByLabelText('Filter materialized views'), 'daily');
    expect(screen.queryByRole('link', { name: 'iceberg.sales.orders_mv' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'iceberg.sales.daily_mv' })).toBeInTheDocument();
  });
});

describe('managed MV detail', () => {
  const renderDetail = (id: number) =>
    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter initialEntries={[`/workflows/mvs/${id}`]}>
          <Routes>
            <Route path="/workflows/mvs/:id" element={<MvDetail />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

  it('shows definition, refresh history, and triggers Refresh now', async () => {
    const calls = stubApi(baseRoutes);
    renderDetail(7);
    expect(await screen.findByRole('heading', { name: 'iceberg.sales.orders_mv' })).toBeInTheDocument();
    expect(await screen.findByText('FRESH')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Refresh now' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/managed_mv/mvs/7/refresh')).toBe(true));
    expect(await screen.findByText('Refresh started for iceberg.sales.orders_mv')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('tab', { name: 'Refresh history' }));
    expect(await screen.findByText('orders_mv__v2')).toBeInTheDocument();
    expect(screen.getByText('25')).toBeInTheDocument();
    expect(screen.getByText('20s')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('tab', { name: 'Definition' }));
    expect(screen.getByRole('tab', { name: 'Definition' })).toHaveAttribute('aria-selected', 'true');
  });

  it('lists schedules for the MV when the schedules feature is installed', async () => {
    stubApi({
      ...baseRoutes,
      'GET /api/v1/features': [{ id: 'schedules', title: 'Schedules', status: 'ok' }],
      'GET /api/v1/schedules/schedules': {
        items: [
          {
            id: 's1',
            name: 'mv:iceberg.sales.orders_mv',
            target_type: 'mv',
            target_id: '7',
            cron: '0 3 * * *',
            timezone: 'UTC',
            enabled: true,
            misfire_policy: 'skip',
            next_run_at: null,
            last_run_at: null,
          },
        ],
        total: 1,
      },
    });
    renderDetail(7);
    await screen.findByRole('heading', { name: 'iceberg.sales.orders_mv' });
    await userEvent.click(screen.getByRole('tab', { name: 'Schedule' }));
    expect(await screen.findByText('mv:iceberg.sales.orders_mv')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument();
  });
});

describe('Save as MV editor action', () => {
  it('is registered and creates an MV from the editor SQL', async () => {
    const calls = stubApi({
      ...baseRoutes,
      'POST /api/v1/managed_mv/mvs': MV7,
    });
    // importing index.tsx registers the action
    expect(mod.path).toBe('workflows/mvs/*');
    const action = getEditorActions().find((a) => a.id === 'managed_mv.save_as_mv');
    expect(action?.label).toBe('Save as MV');

    let panel: ReactNode = null;
    await action!.run({
      sql: 'SELECT 1 AS x',
      selection: '',
      catalog: 'iceberg',
      schema: 'sales',
      setMarkers: () => {},
      openPanel: (_t, node) => {
        panel = node;
      },
      insertText: () => {},
    });

    render(
      <QueryClientProvider client={client()}>
        <MemoryRouter>{panel}</MemoryRouter>
      </QueryClientProvider>,
    );
    const dialog = await screen.findByRole('dialog', { name: 'Save as materialized view' });
    expect(within(dialog).getByLabelText('Catalog')).toHaveValue('iceberg');
    expect(within(dialog).getByLabelText('Schema')).toHaveValue('sales');
    const create = screen.getByRole('button', { name: 'Create MV' });
    expect(create).toBeDisabled();

    await userEvent.type(screen.getByLabelText('Name'), 'orders_mv');
    await userEvent.selectOptions(screen.getByLabelText('Refresh mode'), 'append_incremental');
    expect(screen.getByLabelText('Incremental key')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create MV' })).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Incremental key'), 'order_date');
    await userEvent.selectOptions(screen.getByLabelText('Refresh mode'), 'replace');

    await userEvent.click(screen.getByRole('button', { name: 'Create MV' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/managed_mv/mvs')).toBe(true));
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/managed_mv/mvs');
    expect(post?.body).toEqual({
      catalog: 'iceberg',
      schema_name: 'sales',
      name: 'orders_mv',
      definition_sql: 'SELECT 1 AS x',
      refresh_mode: 'replace',
      keep_versions: 2,
    });
    expect(await screen.findByText('Open MV')).toBeInTheDocument();
  });
});

describe('mv.detail panel slot', () => {
  it('renders registered feature panels', async () => {
    stubApi(baseRoutes);
    registerFeaturePanel('mv.detail', {
      id: 'test.panel',
      Component: (p: Record<string, unknown>) => <div>{`panel for ${String(p.mvFqn)}`}</div>,
    });
    try {
      render(
        <QueryClientProvider client={client()}>
          <MemoryRouter initialEntries={['/workflows/mvs/7']}>
            <Routes>
              <Route path="/workflows/mvs/:id" element={<MvDetail />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>,
      );
      expect(await screen.findByText('panel for iceberg.sales.orders_mv')).toBeInTheDocument();
    } finally {
      resetExtensions();
    }
  });
});

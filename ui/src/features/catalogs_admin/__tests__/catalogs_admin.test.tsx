import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CatalogAdminPage from '../Page';
import { ToastHost, _resetToasts } from '../../../shell/components';

vi.mock('@monaco-editor/react', () => ({
  default: (p: { value?: string }) => <pre data-testid="monaco">{p.value}</pre>,
  DiffEditor: () => null,
}));

type Handler = (init?: RequestInit) => unknown;
type Routes = Record<string, Handler | unknown>;

const CONNECTORS = {
  items: [
    { connector: 'tpch', label: 'TPC-H', fields: [] },
    {
      connector: 'postgresql',
      label: 'PostgreSQL',
      fields: [
        { key: 'connection-url', label: 'Connection URL', type: 'text', secret: false, required: true },
        { key: 'connection-user', label: 'User', type: 'text', secret: false, required: true },
        { key: 'connection-password', label: 'Password', type: 'text', secret: true, required: true },
      ],
    },
  ],
};

const CATALOGS = {
  items: [
    { name: 'demo_tpch', connector: 'tpch', managed: true, drift: 'in_sync', desired_state: 'active', current_version: 1 },
    { name: 'orders_pg', connector: 'postgresql', managed: true, drift: 'missing', desired_state: 'active', current_version: 2 },
    { name: 'legacy_mem', connector: 'memory', managed: false, drift: 'unmanaged', desired_state: null, current_version: null },
  ],
  total: 3,
};

const VERSIONS = {
  items: [
    { version: 1, properties: { 'connection-url': 'jdbc:x' }, created_by: 'alice', created_at: '2026-12-01T10:00:00', note: 'first' },
    { version: 2, properties: { 'connection-url': 'jdbc:y', 'connection-password': '****' }, created_by: 'bob', created_at: '2026-12-02T10:00:00', note: null },
  ],
};

const FEATURES = [{ id: 'catalogs_admin', title: 'Catalog admin', status: 'ok' }];

type Call = { method: string; url: URL; body: unknown };

/** Exact method + pathname routing. Unknown routes answer 404 so tests fail loudly. */
function routeFetch(map: Record<string, Handler | unknown>) {
  const calls: Call[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url, body });
    const key = `${method} ${url.pathname}`;
    if (!(key in map)) return new Response(JSON.stringify({ detail: `no route ${key}` }), { status: 404 });
    const v = map[key];
    const out = typeof v === 'function' ? (v as Handler)(init) : v;
    return new Response(JSON.stringify(out), { status: 200 });
  });
  vi.stubGlobal('fetch', fn);
  return { fn, calls };
}

function renderAt(at: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <ToastHost />
        <Routes>
          <Route path="/admin/catalogs/*" element={<CatalogAdminPage />} />
          <Route path="/admin/catalogs" element={<CatalogAdminPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const base: Routes = {
  'GET /api/v1/features': FEATURES,
  'GET /api/v1/catalogs_admin/connectors': CONNECTORS,
  'GET /api/v1/catalogs_admin/catalogs': CATALOGS,
};

describe('catalog admin', () => {
  beforeEach(() => _resetToasts());
  afterEach(() => vi.unstubAllGlobals());

  it('lists catalogs with managed and drift badges', async () => {
    routeFetch(base);
    renderAt('/admin/catalogs');
    expect(await screen.findByText('demo_tpch')).toBeInTheDocument();
    const seen = Array.from(document.querySelectorAll('[data-drift]')).map((el) => el.getAttribute('data-drift'));
    expect(seen).toEqual(expect.arrayContaining(['in_sync', 'missing', 'unmanaged']));
    expect(screen.getAllByText('managed', { selector: '.sk-badge' }).length).toBe(2);
    expect(screen.getAllByText('no', { selector: '.sk-badge' }).length).toBe(1);
  });

  it('joins federation health: probe, p95 and pull volume with a history link and pushdown flag', async () => {
    routeFetch({
      ...base,
      'GET /api/v1/catalogs_admin/health': {
        minutes: 60,
        items: {
          orders_pg: { probe_ok: true, latency_ms: 12, failure_rate: 0.025, p95_wall_s: 3.4, queries: 5, bytes_pulled: 3 * 1024 ** 3, pushdown_suspect: true },
        },
      },
    });
    renderAt('/admin/catalogs');
    const link = await screen.findByTestId('pull-orders_pg');
    expect(link).toHaveTextContent('5 queries, 3.0 GB');
    expect(link.getAttribute('href')).toContain('/insights/queries');
    expect(screen.getByText('pushdown?')).toBeInTheDocument();
    expect(screen.getByText('2.5%')).toBeInTheDocument();
    expect(screen.getByText('3.4s')).toBeInTheDocument();
  });

  it('wizard: preselected connector, dynamic form masks secrets, creates with the POST body', async () => {
    const { calls } = routeFetch({
      ...base,
      'POST /api/v1/catalogs_admin/catalogs': { ok: true },
      'POST /api/v1/catalogs_admin/catalogs/sales_pg/test': { ok: true, latency_ms: 12 },
      'GET /api/v1/catalogs_admin/catalogs/sales_pg/versions': { items: [] },
      'GET /api/v1/catalogs_admin/catalogs/sales_pg/history': { items: [] },
    });
    renderAt('/admin/catalogs/new?connector=postgresql');

    // Preselected connector skips step 1 and shows its fields.
    const url = await screen.findByLabelText(/Connection URL/);
    expect(screen.getByLabelText(/Password/)).toHaveAttribute('type', 'password');

    // Name is required and validated.
    fireEvent.click(screen.getByRole('button', { name: 'Next: test' }));
    expect(screen.getByText('Catalog name is required')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Catalog name *'), { target: { value: 'sales_pg' } });
    fireEvent.change(url, { target: { value: 'jdbc:postgresql://db:5432/sales' } });
    fireEvent.change(screen.getByLabelText(/^User/), { target: { value: 'app' } });
    fireEvent.change(screen.getByLabelText(/Password/), { target: { value: "o'brien pw" } });
    fireEvent.click(screen.getByRole('button', { name: 'Next: test' }));

    // Review step shows the plaintext warning and masks the secret.
    expect(screen.getByRole('note')).toHaveTextContent('Credentials are stored in plaintext in the Trino catalog store.');
    expect(screen.queryByText(/o'brien pw/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Test connection' }));
    expect(await screen.findByText(/Test passed/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Create catalog' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.pathname === '/api/v1/catalogs_admin/catalogs')).toBe(true));
    const post = calls.find((c) => c.method === 'POST' && c.url.pathname === '/api/v1/catalogs_admin/catalogs')!;
    expect(post.body).toEqual({
      name: 'sales_pg',
      connector: 'postgresql',
      properties: {
        'connection-url': 'jdbc:postgresql://db:5432/sales',
        'connection-user': 'app',
        'connection-password': "o'brien pw",
      },
    });
  });

  it('rollback: versions tab, confirm dialog, POST to rollback/{v}', async () => {
    const { calls } = routeFetch({
      ...base,
      'GET /api/v1/catalogs_admin/catalogs/orders_pg/versions': VERSIONS,
      'GET /api/v1/catalogs_admin/catalogs/orders_pg/history': { items: [] },
      'POST /api/v1/catalogs_admin/catalogs/orders_pg/rollback/1': { ok: true },
    });
    renderAt('/admin/catalogs/orders_pg?tab=versions');

    const rollbackBtn = await screen.findByRole('button', { name: 'Rollback to v1' });
    // The live version (v2) has no rollback button.
    expect(screen.queryByRole('button', { name: 'Rollback to v2' })).toBeNull();
    fireEvent.click(rollbackBtn);

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Roll back orders_pg to v1/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm rollback' }));

    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.pathname.endsWith('/rollback/1'))).toBe(true));
    expect(calls.find((c) => c.url.pathname.endsWith('/rollback/1'))!.method).toBe('POST');
  });

  it('edit drawer warns about drop + create and plaintext credentials', async () => {
    routeFetch({
      ...base,
      'GET /api/v1/catalogs_admin/catalogs/orders_pg/versions': VERSIONS,
      'GET /api/v1/catalogs_admin/catalogs/orders_pg/history': { items: [] },
    });
    renderAt('/admin/catalogs/orders_pg');
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    const dialog = await screen.findByRole('dialog', { name: 'Edit orders_pg' });
    expect(within(dialog).getByText(/Edit = drop \+ create \(brief outage\)/)).toBeInTheDocument();
    expect(within(dialog).getByText('Credentials are stored in plaintext in the Trino catalog store.')).toBeInTheDocument();
  });

  it('delete requires the typed catalog name', async () => {
    routeFetch({
      ...base,
      'GET /api/v1/catalogs_admin/catalogs/demo_tpch/versions': VERSIONS,
      'GET /api/v1/catalogs_admin/catalogs/demo_tpch/history': { items: [] },
    });
    renderAt('/admin/catalogs/demo_tpch');
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Delete catalog' });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'demo_tpch' } });
    expect(confirm).toBeEnabled();
  });

  it('shows not-installed state when the feature is not ok', async () => {
    routeFetch({ 'GET /api/v1/features': [{ id: 'catalogs_admin', title: 'x', status: 'failed' }] });
    renderAt('/admin/catalogs');
    expect(await screen.findByText('Catalog admin is not available')).toBeInTheDocument();
  });
});

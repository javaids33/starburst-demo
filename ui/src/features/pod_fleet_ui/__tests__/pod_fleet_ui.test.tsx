import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';
import {
  aliasRows,
  fleetRows,
  lagLabel,
  lagRank,
  lagTone,
  podStatusTone,
  worstSample,
  type FreshnessSample,
  type PodSummary,
  type PodTableState,
} from '../lib';

const POD_A: PodSummary = {
  pod_id: 'pod-a',
  tenant: 'acme',
  name: 'orders-pod',
  version: '1.2.0',
  endpoint: 'http://pod-a:9000',
  owner: 'data-eng',
  heartbeat_interval_s: 15,
  registered_at: '2026-12-01T00:00:00Z',
  last_heartbeat: new Date().toISOString(),
  status: 'online',
  table_count: 2,
};
const POD_B: PodSummary = { ...POD_A, pod_id: 'pod-b', name: 'billing-pod', tenant: 'globex', status: 'offline', table_count: 0 };

const sample = (over: Partial<FreshnessSample>): FreshnessSample => ({
  pod_id: 'pod-a',
  schema: 'demo',
  table: 't1',
  head_snapshot_id: 200,
  served_snapshot_id: 200,
  lag_snapshots: 0,
  lag_seconds: 0,
  state: 'fresh',
  sampled_at: '2026-12-18T10:00:00Z',
  ...over,
});

const TABLES: PodTableState[] = [
  {
    schema: 'demo',
    table: 't1',
    alias: 'orders',
    row_filter: "region = 'eu'",
    policy_version: 'v3',
    served_snapshot_id: 150,
    loaded_rows: 1234,
    loaded_at: '2026-12-18T09:00:00Z',
  },
  { schema: 'demo', table: 't2', alias: null, row_filter: null, policy_version: null, served_snapshot_id: null, loaded_rows: null, loaded_at: null },
];

const CURRENT: FreshnessSample[] = [
  sample({ table: 't1', head_snapshot_id: 200, served_snapshot_id: 150, lag_snapshots: 2, lag_seconds: 300, state: 'lagging' }),
  sample({ table: 't2', head_snapshot_id: 90, served_snapshot_id: 90, lag_snapshots: 0, lag_seconds: 0, state: 'fresh' }),
];

function route(url: string, routes: Record<string, unknown>): Response {
  const u = new URL(url, 'http://localhost');
  if (u.pathname === '/api/v1/features') {
    return new Response(JSON.stringify(routes['features'] ?? []), { status: 200 });
  }
  for (const [key, value] of Object.entries(routes)) {
    if (key === 'features') continue;
    if (u.pathname === key) {
      if (typeof value === 'function') return (value as () => Response)();
      return new Response(JSON.stringify(value), { status: 200 });
    }
  }
  return new Response('{"detail":"not found"}', { status: 404 });
}

function mockApi(routes: Record<string, unknown>) {
  const f = vi.fn(async (url: string) => route(url, routes));
  vi.stubGlobal('fetch', f);
  return f;
}

const FEATURES = [
  { id: 'pod_registry', title: 'Pod registry', status: 'ok' },
  { id: 'pod_freshness', title: 'Pod freshness', status: 'ok' },
];

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/data/pods']}>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('pod_fleet_ui lib', () => {
  it('ranks states stale > lagging > unknown > fresh', () => {
    expect(lagRank('stale')).toBeGreaterThan(lagRank('lagging'));
    expect(lagRank('lagging')).toBeGreaterThan(lagRank('unknown'));
    expect(lagRank('unknown')).toBeGreaterThan(lagRank('fresh'));
    expect(lagRank('weird')).toBe(lagRank('unknown'));
  });

  it('worst sample is the highest state, then the largest lag', () => {
    const w = worstSample([
      sample({ table: 'a', state: 'fresh', lag_seconds: 0 }),
      sample({ table: 'b', state: 'lagging', lag_seconds: 90, lag_snapshots: 1 }),
      sample({ table: 'c', state: 'lagging', lag_seconds: 500, lag_snapshots: 4 }),
      sample({ table: 'd', state: 'unknown', lag_seconds: null, lag_snapshots: null }),
    ]);
    expect(w?.table).toBe('c');
    expect(worstSample([])).toBeUndefined();
  });

  it('fleet rows join pods with their worst sample and use table_count', () => {
    const rows = fleetRows([POD_A, POD_B], CURRENT);
    expect(rows[0]).toMatchObject({ pod_id: 'pod-a', tables: 2, lag_state: 'lagging', lag_seconds: 300, lag_snapshots: 2 });
    expect(rows[1]).toMatchObject({ pod_id: 'pod-b', tables: 0, lag_state: null, lag_seconds: null });
  });

  it('alias rows compare the served snapshot with the head and default unknown state', () => {
    const rows = aliasRows(TABLES, CURRENT);
    expect(rows[0]).toMatchObject({ fqn: 'demo.t1', alias: 'orders', served_snapshot_id: 150, head_snapshot_id: 200, state: 'lagging' });
    expect(rows[1]).toMatchObject({ alias: 'demo.t2', served_snapshot_id: 90, head_snapshot_id: 90, state: 'fresh' });
    const orphan = aliasRows([TABLES[1]], []);
    expect(orphan[0]).toMatchObject({ head_snapshot_id: null, state: 'unknown', lag_seconds: null });
  });

  it('maps statuses and states to tones and labels lag', () => {
    expect(podStatusTone('online')).toBe('success');
    expect(podStatusTone('stale')).toBe('warn');
    expect(podStatusTone('offline')).toBe('danger');
    expect(lagTone('stale')).toBe('danger');
    expect(lagTone(null)).toBe('muted');
    expect(lagLabel('fresh', 0, 0)).toBe('fresh');
    expect(lagLabel('unknown', null, null)).toBe('unknown');
    expect(lagLabel('lagging', 2, 300)).toBe('2 snap / 300s');
    expect(lagLabel(null, null, null)).toBe('-');
  });
});

describe('pod_fleet_ui feature module', () => {
  it('registers under the Data section at data/pods with no parent', () => {
    expect(mod.id).toBe('pod_fleet_ui');
    expect(mod.section).toBe('Data');
    expect(mod.path).toBe('data/pods');
    expect(mod.parent).toBeUndefined();
  });
});

describe('pod_fleet_ui page', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('renders the fleet table with status badges, tables and worst lag', async () => {
    mockApi({
      features: FEATURES,
      '/api/v1/pod_registry': { items: [POD_A, POD_B], total: 2 },
      '/api/v1/pod_freshness/current': { items: CURRENT, total: 2 },
    });
    renderPage();
    expect(await screen.findByText('orders-pod')).toBeInTheDocument();
    expect(screen.getByText('billing-pod')).toBeInTheDocument();
    const onlineBadge = screen.getByText('online');
    expect(onlineBadge).toHaveAttribute('data-tone', 'success');
    expect(screen.getByText('offline')).toHaveAttribute('data-tone', 'danger');
    const lagging = screen.getAllByText('lagging').find((el) => el.classList.contains('sk-badge'));
    expect(lagging).toHaveAttribute('data-tone', 'warn');
  });

  it('shows the empty state with a link to data/pods/new', async () => {
    mockApi({
      features: FEATURES,
      '/api/v1/pod_registry': { items: [], total: 0 },
      '/api/v1/pod_freshness/current': { items: [], total: 0 },
    });
    renderPage();
    expect(await screen.findByText('No pods registered yet')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'Create a pod config' });
    expect(link).toHaveAttribute('href', '/data/pods/new');
  });

  it('shows an error state when the registry call fails', async () => {
    mockApi({
      features: FEATURES,
      '/api/v1/pod_registry': () => new Response('{"detail":"boom"}', { status: 500 }),
      '/api/v1/pod_freshness/current': { items: [], total: 0 },
    });
    renderPage();
    await waitFor(() => expect(screen.queryByText('orders-pod')).not.toBeInTheDocument());
    expect((await screen.findAllByText(/boom/i)).length).toBeGreaterThan(0);
  });

  it('shows the not-installed state and skips the registry call when pod_registry is absent', async () => {
    const f = mockApi({ features: [] });
    renderPage();
    expect(await screen.findByText('Pod registry is not installed')).toBeInTheDocument();
    const urls = f.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('/api/v1/pod_registry'))).toBe(false);
  });

  it('opens the drawer with served vs head snapshots for a pod', async () => {
    mockApi({
      features: FEATURES,
      '/api/v1/pod_registry': { items: [POD_A], total: 1 },
      '/api/v1/pod_registry/pod-a': { ...POD_A, tables: TABLES },
      '/api/v1/pod_freshness/current': { items: CURRENT, total: 2 },
      '/api/v1/pod_freshness/history': { items: [], total: 0 },
    });
    renderPage();
    fireEvent.click(await screen.findByText('orders-pod'));
    const dialog = await screen.findByRole('dialog');
    expect((await within(dialog).findAllByText('orders')).length).toBeGreaterThan(0);
    expect(within(dialog).getByText('150')).toBeInTheDocument();
    expect(within(dialog).getByText('200')).toBeInTheDocument();
    expect(await within(dialog).findByText('No samples yet')).toBeInTheDocument();
  });
});

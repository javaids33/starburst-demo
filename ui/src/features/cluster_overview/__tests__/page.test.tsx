import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Page from '../Page';

// recharts' ResponsiveContainer needs ResizeObserver, which jsdom does not provide.
if (!('ResizeObserver' in globalThis)) {
  (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const QID = '20261218_120000_00001_abcde';

const summary = {
  version: '484',
  uptime: 639,
  uptime_text: '10.65m',
  environment: 'console_dev',
  coordinator: true,
  starting: false,
  active_nodes: 1,
  running: 1,
  queued: 0,
  blocked: 0,
  heap_used_bytes: 1_000_000,
  heap_max_bytes: 3_000_000,
  cpu_load: 0.2,
  processors: 12,
  nodes: [{ node_id: 'node-a', http_uri: 'http://172.26.0.7:8080', node_version: '484', coordinator: true, state: 'active' }],
};

const history = {
  items: [
    { ts: '2026-12-18T12:00:00Z', up: true, active_nodes: 1, running: 1, queued: 0, blocked: 0, failed_1m: 0,
      finished_1m: 2, heap_used_bytes: 1000, heap_max_bytes: 3000, cpu_load: 0.1 },
  ],
  total: 1,
  minutes: 60,
};

const live = {
  items: [
    {
      query_id: QID,
      state: 'RUNNING',
      user: 'alice',
      source: 'console-ui',
      query: 'SELECT count(*) FROM tpch.sf100.lineitem',
      resource_group_id: ['global'],
      queued_time_ms: 0,
      analysis_time_ms: 1,
      planning_time_ms: 2,
      created: '2026-12-19 01:28:45.220 UTC',
      started: '2026-12-19 01:28:46.000 UTC',
    },
  ],
  total: 1,
};

type Call = { url: string; method: string };

function stubApi(killStatus = 200) {
  const calls: Call[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    calls.push({ url, method });
    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
    if (url.endsWith('/api/v1/cluster_overview/summary')) return json(summary);
    if (url.includes('/api/v1/cluster_overview/history')) return json(history);
    if (url.endsWith('/api/v1/cluster_overview/queries/live')) return json(live);
    if (url.endsWith('/api/v1/settings/public')) return json({ env: 'dev', public_trino_url: 'http://localhost:8080', auth_mode: 'header' });
    if (url.endsWith(`/kill`) && method === 'POST') {
      return killStatus === 200 ? json({ query_id: QID, killed: true }) : json({ detail: 'admin only' }, killStatus);
    }
    return json({ detail: 'not found' }, 404);
  });
  vi.stubGlobal('fetch', fn);
  return { fn, calls };
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('cluster overview page', () => {
  it('shows version, nodes, live queries and the Trino UI link', async () => {
    stubApi();
    renderPage();
    expect((await screen.findAllByText(/484/)).length).toBeGreaterThan(0);
    expect((await screen.findAllByText('node-a')).length).toBeGreaterThan(0);
    const link = await screen.findByRole('link', { name: 'Open in Trino UI' });
    expect(link).toHaveAttribute('href', 'http://localhost:8080/ui');
    const q = await screen.findByRole('link', { name: QID });
    expect(q).toHaveAttribute('href', `/insights/queries/${QID}`);
  });

  it('asks for confirmation before killing and posts the kill', async () => {
    const { calls } = stubApi();
    renderPage();
    const killBtn = await screen.findByRole('button', { name: `Kill query ${QID}` });
    fireEvent.click(killBtn);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/killed from Trino Console/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST')).toBe(false);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Kill query' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith(`/queries/${QID}/kill`))).toBe(true),
    );
  });

  it('cancelling the confirm does not post', async () => {
    const { calls } = stubApi();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: `Kill query ${QID}` }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(calls.some((c) => c.method === 'POST')).toBe(false);
  });

  it('switches the history range', async () => {
    const { calls } = stubApi();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: '24h' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('minutes=1440'))).toBe(true));
  });
});

import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../test/helpers';
import mod from './index';
import Page from './Page';
import type { Overview } from './overview';

const OVERVIEW: Overview = {
  since: '24h',
  from: '2026-12-17T12:00:00+00:00',
  to: '2026-12-18T12:00:00+00:00',
  kpis: { queries: 10, failed: 2, failure_rate: 0.2, p50_wall_s: 1.5, p95_wall_s: 9.25, active_users: 3 },
  queries_per_hour: [
    { bucket: '2026-12-18T11:00:00+00:00', total: 4, failed: 1, by_state: { FINISHED: 3, FAILED: 1 } },
    { bucket: '2026-12-18T12:00:00+00:00', total: 0, failed: 0, by_state: {} },
  ],
  top_error_codes: [{ error_code: 'USER_ERROR', error_type: 'USER_ERROR', count: 2 }],
  top_users: [{ user_name: 'alice', cpu_s: 12.5, queries: 7 }],
  top_sources: [{ source: 'console-ui', queries: 8, failed: 1 }],
  recent_failures: [
    {
      query_id: 'q1',
      user_name: 'alice',
      source: 'console-ui',
      error_code: 'USER_ERROR',
      failure_message: 'boom',
      end_time: '2026-12-18T11:59:00+00:00',
      wall_s: 0.4,
      sql: 'SELECT 1/0',
    },
  ],
};

beforeAll(() => {
  // recharts' ResponsiveContainer needs ResizeObserver, which jsdom does not provide.
  if (!('ResizeObserver' in globalThis)) {
    class ResizeObserverStub {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
  }
});

function renderPage(path = '/observability') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/observability" element={<Page />} />
          <Route path="/insights/queries/:id" element={<div>query detail page</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function features(extra: string[] = []) {
  return [
    { id: 'obs_dashboard', title: 'Overview', status: 'ok' },
    ...extra.map((id) => ({ id, title: id, status: 'ok' })),
    { id: 'storage_growth', title: 'storage', status: 'failed', error: 'boom' },
  ];
}

afterEach(() => {
  cleanup();
});

describe('obs_dashboard module', () => {
  it('registers in the Observability section at path observability, order 0', () => {
    expect(mod.id).toBe('obs_dashboard');
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability');
    expect(mod.order).toBe(0);
  });
});

describe('obs_dashboard page', () => {
  it('renders KPI tiles and the failure table from the overview only (no optional features)', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': features(),
      '/api/v1/obs_dashboard/overview': OVERVIEW,
    });
    renderPage();
    const kpis = await screen.findByTestId('kpis');
    expect(kpis.textContent).toContain('Queries');
    expect(kpis.textContent).toContain('10');
    expect(kpis.textContent).toContain('20.0%');
    expect(kpis.textContent).not.toContain('Running now');
    expect(await screen.findByRole('link', { name: 'q1' })).toHaveAttribute('href', '/insights/queries/q1');

    const urls = fetchFn.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('/cluster_overview/'))).toBe(false);
    expect(urls.some((u) => u.includes('/storage_growth/'))).toBe(false);
    expect(urls.some((u) => u.includes('/incidents/'))).toBe(false);
  });

  it('applies the selected range to the overview request', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': features(),
      '/api/v1/obs_dashboard/overview': OVERVIEW,
    });
    renderPage();
    await screen.findByTestId('kpis');
    fireEvent.click(screen.getByRole('button', { name: '7d' }));
    await waitFor(() => {
      const urls = fetchFn.mock.calls.map((c) => String(c[0]));
      expect(urls.some((u) => u.includes('/obs_dashboard/overview?since=7d'))).toBe(true);
    });
    expect(screen.getByRole('button', { name: '7d' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('excludes console-* sources by default and lets the user include them', async () => {
    const fetchFn = mockFetch({
      '/api/v1/features': features(),
      '/api/v1/obs_dashboard/overview': OVERVIEW,
    });
    renderPage();
    await screen.findByTestId('kpis');
    const box = screen.getByLabelText(/Exclude console-\* sources/);
    expect(box).toBeChecked();
    fireEvent.click(box);
    await waitFor(() => {
      const urls = fetchFn.mock.calls.map((c) => String(c[0]));
      expect(urls.some((u) => u.includes('exclude_platform=false'))).toBe(true);
    });
  });

  it('shows table sizes from total_bytes in the Largest tables panel', async () => {
    mockFetch({
      '/api/v1/features': [...features(), { id: 'storage_growth', title: 's', status: 'ok' }],
      '/api/v1/obs_dashboard/overview': OVERVIEW,
      '/api/v1/storage_growth/top': { items: [{ fqn: 'iceberg.m.t1', total_bytes: 7822020 }] },
    });
    renderPage();
    const panel = await screen.findByLabelText('Largest tables');
    await waitFor(() => expect(panel.textContent).not.toContain('0 B'));
    expect(panel.textContent).toContain('iceberg.m.t1');
  });

  it('shows the running-now tile and cluster panel only when cluster_overview is installed', async () => {
    mockFetch({
      '/api/v1/features': features(['cluster_overview']),
      '/api/v1/obs_dashboard/overview': OVERVIEW,
      '/api/v1/cluster_overview/summary': { running: 4, queued: 1, active_nodes: 2 },
    });
    renderPage();
    const kpis = await screen.findByTestId('kpis');
    await waitFor(() => expect(kpis.textContent).toContain('Running now'));
    expect(await screen.findByLabelText('Cluster')).toBeInTheDocument();
  });

  it('links a failed query row to its detail page', async () => {
    mockFetch({
      '/api/v1/features': features(),
      '/api/v1/obs_dashboard/overview': OVERVIEW,
    });
    renderPage();
    const link = await screen.findByRole('link', { name: 'q1' });
    fireEvent.click(link);
    expect(await screen.findByText('query detail page')).toBeInTheDocument();
  });

  it('shows an error state when the overview request fails', async () => {
    mockFetch({
      '/api/v1/features': features(),
      '/api/v1/obs_dashboard/overview': new Response(JSON.stringify({ detail: 'bad range' }), { status: 400 }),
    });
    renderPage();
    expect(await screen.findByText('bad range')).toBeInTheDocument();
  });
});

import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { vi } from 'vitest';
import { MvDetail } from '../MvDetail';
import { MvList } from '../MvList';
import { TableTrustBadge } from '../TableTrustBadge';
import type { Trust } from '../lib';

const trust = (o: Partial<Trust>): Trust => ({
  verdict: 'trustworthy', label: 'Trustworthy', summary: 'Fresh, refreshed 4m ago, next refresh 06:00 UTC in 3h 12m, SLA ok',
  reasons: [], age_s: 240, last_refreshed_at: '2026-01-01T02:43:00Z', last_refresh_state: 'succeeded', serving_version: 2,
  sources_changed: false, next_refresh_at: '2026-01-01T06:00:00Z', next_refresh_in_s: 11520, overdue: false, sla_state: 'ok',
  next_refresh_source: { type: 'mv', name: 'mv:x', cron: '0 6 * * *', timezone: 'UTC' }, ...o,
});
const MV = {
  id: 7, catalog: 'iceberg', schema_name: 'sales', name: 'orders_mv', definition_sql: 'SELECT 1', refresh_mode: 'replace',
  incremental_key: null, owner: 'alice', team: 'a', description: null, depends_on: [], live_version: 2, job_id: null,
  keep_versions: 2, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', trust: trust({}),
};
const FAILING = { ...MV, id: 8, name: 'bad_mv', trust: trust({ verdict: 'failing', label: 'Failing', summary: 'Failing: still serving v2 (last good)' }) };

function stub(routes: Record<string, unknown>) {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const u = new URL(String(input), 'http://localhost');
    const key = `${init?.method ?? 'GET'} ${u.pathname}`;
    if (!(key in routes)) return new Response(JSON.stringify({ detail: 'nf' }), { status: 404 });
    return new Response(JSON.stringify(routes[key]), { status: 200 });
  }));
}
const wrap = (ui: React.ReactNode, at = '/') => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter>
  </QueryClientProvider>
);

describe('MV trust', () => {
  it('list shows a trust verdict and next refresh per MV, with no per-row staleness calls', async () => {
    stub({ 'GET /api/v1/managed_mv/mvs': { items: [MV, FAILING], total: 2 } });
    render(wrap(<MvList />));
    await screen.findByRole('link', { name: 'iceberg.sales.orders_mv' });
    const badges = screen.getAllByTestId('mv-trust');
    expect(badges.map((b) => b.getAttribute('data-verdict'))).toEqual(['failing', 'trustworthy']);
    expect(screen.getAllByText('Next refresh').length).toBeGreaterThan(0);
  });

  it('list orders failing first and shows schedule, last status and error', async () => {
    const failing = { ...FAILING, last_refresh: { state: 'failed', started_at: '2026-01-01T02:00:00Z', finished_at: '2026-01-01T02:00:30Z', error: 'boom table missing' } };
    stub({ 'GET /api/v1/managed_mv/mvs': { items: [MV, failing], total: 2 } });
    render(wrap(<MvList />));
    await screen.findByRole('link', { name: 'iceberg.sales.bad_mv' });
    const links = screen.getAllByRole('link').map((a) => a.textContent);
    expect(links.indexOf('iceberg.sales.bad_mv')).toBeLessThan(links.indexOf('iceberg.sales.orders_mv'));
    expect(screen.getAllByText('0 6 * * *').length).toBe(2);
    expect(screen.getByText(/boom table missing/)).toBeInTheDocument();
  });

  it('detail header shows the one-line summary', async () => {
    stub({ 'GET /api/v1/managed_mv/mvs/7': MV, 'GET /api/v1/managed_mv/mvs/7/staleness': { stale: false, sources: [] } });
    render(wrap(<Routes><Route path="/workflows/mvs/:id" element={<MvDetail />} /></Routes>, '/workflows/mvs/7'));
    expect(await screen.findByTestId('mv-trust-summary')).toHaveTextContent('Fresh, refreshed 4m ago, next refresh 06:00 UTC in 3h 12m, SLA ok');
  });

  it('table badge appears for an MV and not for a plain table', async () => {
    stub({
      'GET /api/v1/features': [{ id: 'managed_mv', title: 'MVs', status: 'ok' }],
      'GET /api/v1/managed_mv/mvs/iceberg.sales.orders_mv': MV,
    });
    const { unmount } = render(wrap(<TableTrustBadge table={{ catalog: 'iceberg', schema: 'sales', table: 'orders_mv', connector: 'iceberg' }} />));
    expect(await screen.findByTestId('mv-table-badge')).toHaveAttribute('data-verdict', 'trustworthy');
    unmount();
    render(wrap(<TableTrustBadge table={{ catalog: 'iceberg', schema: 'sales', table: 'plain', connector: 'iceberg' }} />));
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByTestId('mv-table-badge')).toBeNull();
  });
});

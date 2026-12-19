import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import ChargebackPage from '../Page';
import { budgetTone, budgetWidth, currentPeriod, displayRows, isValidPeriod, normalizeDrill, type Report } from '../model';

const report: Report = {
  rows: [
    { key: 'finance', queries: 4, cpu_s: 120, scan_bytes: 2048, cost_usd: 8.5, share_pct: 60, budget_used_pct: 85 },
    { key: 'marketing', queries: 2, cpu_s: 30, scan_bytes: 512, cost_usd: 2.5, share_pct: 20, budget_used_pct: null },
    { key: 'Unassigned', queries: 1, cpu_s: 5, scan_bytes: 64, cost_usd: 1, share_pct: 10, budget_used_pct: null },
  ],
  totals: { allocated: 12, idle: 3, cluster: 15 },
};

const drill = {
  team: 'finance',
  period: '2026-11',
  users: [
    {
      user: 'alice',
      queries: 2,
      cpu_s: 100,
      scan_bytes: 1024,
      cost_usd: 6,
      items: [{ query_id: 'q-alice-1', user: 'alice', end_time: null, cpu_s: 60, scan_bytes: 512, cost_usd: 3.5 }],
    },
    { user: 'bob', queries: 2, cpu_s: 20, scan_bytes: 1024, cost_usd: 2.5 },
  ],
};

type Call = { method: string; path: string; search: URLSearchParams; body: unknown };
let calls: Call[] = [];
let features: unknown[] = [{ id: 'chargeback', title: 'Chargeback', status: 'ok' }];

function routeFor(c: Call): unknown {
  if (c.path === '/api/v1/features') return features;
  if (c.path === '/api/v1/chargeback/report') return report;
  if (c.path === '/api/v1/chargeback/report.csv') return new Response('team,queries\nfinance,4\n', { status: 200 });
  if (c.path === '/api/v1/chargeback/snapshots' && c.method === 'POST') {
    return { id: 7, period: (c.body as { period: string }).period, generated_at: '2026-12-01T00:00:00Z', pricing_ids: [1] };
  }
  if (c.path === '/api/v1/chargeback/snapshots') return { items: [], total: 0 };
  if (c.path === '/api/v1/chargeback/teams/finance/drill') return drill;
  return { detail: 'not found' };
}

function mockFetch() {
  calls = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const u = new URL(String(input), 'http://localhost');
      const c: Call = {
        method: init?.method ?? 'GET',
        path: u.pathname,
        search: u.searchParams,
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      };
      calls.push(c);
      const body = routeFor(c);
      if (body instanceof Response) return body;
      return new Response(JSON.stringify(body), { status: c.path.endsWith('/detail') ? 404 : 200 });
    }),
  );
}

const wrap = (el: React.ReactNode, path = '/?period=2026-11') => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[path]}>{el}</MemoryRouter>
  </QueryClientProvider>
);

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  features = [{ id: 'chargeback', title: 'Chargeback', status: 'ok' }];
  mockFetch();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('chargeback model', () => {
  it('module descriptor', () => {
    expect(mod.id).toBe('chargeback');
    expect(mod.section).toBe('Insights');
    expect(mod.path).toBe('insights/chargeback');
  });
  it('budget tones and widths', () => {
    expect(budgetTone(79.9)).toBe('success');
    expect(budgetTone(80)).toBe('warn');
    expect(budgetTone(100)).toBe('danger');
    expect(budgetWidth(150)).toBe(100);
    expect(budgetWidth(-5)).toBe(0);
  });
  it('period validation and default', () => {
    expect(isValidPeriod('2026-11')).toBe(true);
    expect(isValidPeriod('2026-13')).toBe(false);
    expect(isValidPeriod('26-11')).toBe(false);
    expect(currentPeriod(new Date(2026, 4, 9))).toBe('2026-05');
  });
  it('always appends one unallocated row from totals.idle and drops API idle rows', () => {
    const rows = displayRows({
      rows: [...report.rows, { key: 'Unallocated capacity', queries: 0, cpu_s: 0, scan_bytes: 0, cost_usd: 99, share_pct: 0, budget_used_pct: null }],
      totals: report.totals,
    });
    const idle = rows.filter((r) => r.key === 'Unallocated capacity');
    expect(idle).toHaveLength(1);
    expect(idle[0].cost_usd).toBe(3);
    expect(idle[0].share_pct).toBeCloseTo(20);
    expect(rows).toHaveLength(report.rows.length + 1);
  });
  it('adds no idle row when idle is already spread across teams (allocate_idle)', () => {
    const rows = displayRows({ ...report, allocate_idle: true });
    expect(rows.some((r) => r.key === 'Unallocated capacity')).toBe(false);
    expect(rows).toHaveLength(report.rows.length);
  });
});

describe('chargeback ui', () => {
  it('shows the report, totals and always-visible unallocated row', async () => {
    render(wrap(<ChargebackPage />));
    expect(await screen.findByText('finance')).toBeInTheDocument();
    // one tile label and one table row
    expect(screen.getAllByText('Unallocated capacity').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('$3.00').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByTestId('budget-bar').length).toBeGreaterThan(0);
    const report_call = calls.find((c) => c.path === '/api/v1/chargeback/report');
    expect(report_call?.search.get('period')).toBe('2026-11');
    expect(report_call?.search.get('group_by')).toBe('team');
  });

  it('refetches when the month changes', async () => {
    render(wrap(<ChargebackPage />));
    await screen.findByText('finance');
    fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2026-10' } });
    await waitFor(() => {
      expect(calls.some((c) => c.path === '/api/v1/chargeback/report' && c.search.get('period') === '2026-10')).toBe(true);
    });
  });

  it('drills team -> users -> queries', async () => {
    render(wrap(<ChargebackPage />));
    fireEvent.click(await screen.findByText('finance'));
    const drawer = await screen.findByText('alice');
    expect(drawer).toBeInTheDocument();
    expect(screen.getByText('bob')).toBeInTheDocument();
    fireEvent.click(screen.getByText('alice'));
    const section = await screen.findByRole('region', { name: 'User queries' });
    expect(within(section).getByText('q-alice-1')).toBeInTheDocument();
    const drillCall = calls.find((c) => c.path === '/api/v1/chargeback/teams/finance/drill');
    expect(drillCall?.search.get('period')).toBe('2026-11');
  });

  it('normalizes the real API drill payload (by_user, top_queries)', async () => {
    const payload = {
      team: 'data-eng',
      period: '2026-12',
      by_user: [{ key: 'eve.etl', queries: 239, cpu_s: 4.7, scan_bytes: 100, cost_usd: 0.0002 }],
      by_workload_type: [],
      by_catalog: [],
      daily: [],
      top_queries: [{ query_id: 'q1', end_time: '2026-12-19T15:34:21Z', user_name: 'eve.etl', cost_total_usd: 0.00001, sql: 'select 1' }],
    };
    const d = normalizeDrill(payload);
    expect(d.users[0].user).toBe('eve.etl');
    expect(d.users[0].items?.[0].query_id).toBe('q1');
    expect(normalizeDrill({ team: 't', period: 'p' }).users).toEqual([]);
  });

  it('a malformed drill payload does not blank the page', async () => {
    const orig = drill.users;
    (drill as { users: unknown }).users = undefined;
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    render(wrap(<ChargebackPage />));
    fireEvent.click(await screen.findByText('finance'));
    await screen.findByText('No queries');
    expect(screen.getByText('Chargeback')).toBeInTheDocument();
    (drill as { users: unknown }).users = orig;
  });

  it('CSV button downloads the export with the selected period', async () => {
    const createUrl = vi.fn(() => 'blob:csv');
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: createUrl, revokeObjectURL: revoke });
    render(wrap(<ChargebackPage />));
    await screen.findByText('finance');
    fireEvent.click(screen.getByRole('button', { name: 'CSV' }));
    await waitFor(() => expect(createUrl).toHaveBeenCalled());
    const csv = calls.find((c) => c.path === '/api/v1/chargeback/report.csv');
    expect(csv?.search.get('period')).toBe('2026-11');
    expect(revoke).toHaveBeenCalledWith('blob:csv');
  });

  it('snapshot button posts the selected period', async () => {
    render(wrap(<ChargebackPage />));
    await screen.findByText('finance');
    fireEvent.click(screen.getByRole('button', { name: 'Snapshot' }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/chargeback/snapshots');
      expect(post?.body).toEqual({ period: '2026-11' });
    });
  });

  it('shows an empty state when the feature is not installed', async () => {
    features = [{ id: 'chargeback', title: 'Chargeback', status: 'failed' }];
    render(wrap(<ChargebackPage />));
    expect(await screen.findByText('Chargeback is not installed')).toBeInTheDocument();
  });

  it('links to team admin and unmapped users', async () => {
    render(wrap(<ChargebackPage />));
    await screen.findByText('finance');
    expect(screen.getByRole('link', { name: 'Unmapped users' })).toHaveAttribute('href', '/admin/teams?tab=unmapped');
    expect(screen.getByRole('link', { name: 'Manage teams' })).toHaveAttribute('href', '/admin/teams');
  });
});

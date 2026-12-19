import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import Page from '../Page';
import { droppable, hotShare, idleLabel, summarizeResult } from '../model';
import { listParams } from '../Datasets';
import type { Candidate, Dataset, Overview } from '../types';

const base = {
  fqn: 'iceberg.finance_mart.revenue', catalog: 'iceberg', schema: 'finance_mart', name: 'revenue', kind: 'table', origin: 'native',
  rating: 'hot', history_limited: false, reads_7d: 40, reads_30d: 100, reads_90d: 300, users_30d: 5, users_90d: 7, tools_30d: 2,
  tools_90d: 3, tools: ['tableau'], writer_tools: [], pipeline_only: false, last_read_at: new Date().toISOString(), last_write_at: null,
  idle_days: 0.1, never_read: false, storage_bytes: 2048, owner: 'mia', team: 'marketing', keep: false, certified: false, status: null, dependents: [],
} as unknown as Dataset;

const overview: Overview = {
  total: 3,
  counts: { hot: 1, warm: 0, cool: 0, cold: 1, dormant: 1 },
  bytes: { hot: 2048, warm: 0, cool: 0, cold: 1000, dormant: 5_000_000 },
  total_bytes: 5_003_048,
  kinds: { table: 3 },
  origins: { native: 3 },
  history_days: 30,
  sources: { lineage: true, storage_growth: false },
  thresholds: { hot_reads_7d: 10, warm_reads_30d: 3, cool_days: 30, cold_days: 90 },
  top_hot: [{ fqn: base.fqn, reads_7d: 40, users_30d: 5, tools_30d: 2, owner: 'mia' }],
  by_schema: [
    {
      catalog: 'iceberg', schema: 'finance_mart', total: 3, bytes: 5_003_048,
      counts: { hot: 1, warm: 0, cool: 0, cold: 1, dormant: 1 },
      cells: [
        { fqn: base.fqn, name: 'revenue', rating: 'hot', reads_30d: 100 },
        { fqn: 'iceberg.finance_mart.old', name: 'old', rating: 'dormant', reads_30d: 0 },
      ],
    },
  ],
};

const cand = (over: Partial<Candidate>): Candidate =>
  ({ ...base, rating: 'dormant', safe: true, blockers: [], soft_warnings: 0, idle_days_effective: 120, storage_usd_month: 0.5, refresh_usd_30d: 0, ...over }) as Candidate;

const cleanup = {
  items: [
    cand({ fqn: 'iceberg.raw.dead', name: 'dead', storage_bytes: 5_000_000 }),
    cand({ fqn: 'iceberg.mart.kept', name: 'kept', safe: false, blockers: [{ kind: 'keep_tag', severity: 'hard', message: 'tagged keep/critical' }] }),
  ],
  total: 2,
  summary: { idle_days: 60, candidates: 2, safe: 1, blocked: 1, reclaim_bytes: 5_000_000, reclaim_usd_month: 0.5, all_bytes: 5_002_048, refresh_usd_30d: 0, currency: 'USD', history_days: 30, history_warning: 'usage history covers 30 days' },
};

function renderPage(url = '/') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const routes = {
  '/api/v1/features': [{ id: 'dataset_heat', title: 'Dataset heat', status: 'ok' }],
  '/api/v1/dataset_heat/overview': overview,
  '/api/v1/dataset_heat/datasets': { items: [base], total: 1, history_days: 30 },
  '/api/v1/dataset_heat/cleanup': cleanup,
};

afterEach(() => vi.unstubAllGlobals());

describe('dataset_heat model', () => {
  it('registers under Observability', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/heat');
  });
  it('formats idle labels and shares', () => {
    expect(idleLabel(null, true)).toBe('never');
    expect(idleLabel(0.2, false)).toBe('today');
    expect(idleLabel(41.4, false)).toBe('41d ago');
    expect(hotShare({ hot: 1, warm: 1, cool: 0, cold: 2, dormant: 0 })).toBe(50);
  });
  it('builds list params from filters and ignores a non-numeric idle value', () => {
    const p = listParams({ rating: 'cold', schema: '', kind: '', origin: '', owner: '', q: '', min_idle_days: '75' });
    expect(p).toMatchObject({ rating: 'cold', min_idle_days: 75, sort: 'reads_30d' });
    expect(listParams({ rating: '', schema: '', kind: '', origin: '', owner: '', q: '', min_idle_days: 'x' })).not.toHaveProperty('min_idle_days');
  });
  it('only lets safe selected rows be dropped', () => {
    const items = cleanup.items;
    expect(droppable(items, new Set(items.map((i) => i.fqn)))).toEqual(['iceberg.raw.dead']);
  });
  it('summarises action results', () => {
    expect(summarizeResult({ action: 'schedule_drop', results: [{ fqn: 'a', ok: true }, { fqn: 'b', ok: false }], release: { id: 9 }, mode: 'release' })).toContain('planned release 9');
    expect(summarizeResult({ action: 'schedule_drop', results: [{ fqn: 'a', ok: true }], release: null, mode: 'tag_only' })).toContain('tagged only');
  });
});

describe('dataset_heat page', () => {
  it('shows counts per rating, the heat grid and the history warning', async () => {
    mockFetch(routes);
    renderPage();
    await waitFor(() => expect(screen.getByText('Heat grid by schema')).toBeInTheDocument());
    expect(screen.getByLabelText('iceberg.finance_mart.old dormant')).toBeInTheDocument();
    expect(screen.getByText(/Usage history covers 30 days/)).toBeInTheDocument();
    expect(screen.getByText('Dataset heat')).toBeInTheDocument();
  });

  it('lists datasets and filters server side by idle days', async () => {
    const fetchFn = mockFetch(routes);
    renderPage('/?tab=datasets');
    await waitFor(() => expect(screen.getByText('iceberg.finance_mart.revenue')).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Days since last read >='), { target: { value: '90' } });
    await waitFor(() => expect(fetchFn.mock.calls.some((c) => String(c[0]).includes('min_idle_days=90'))).toBe(true));
  });

  it('cleanup tab: blockers shown, only safe rows can be scheduled, action posts the selection', async () => {
    const fetchFn = mockFetch({
      ...routes,
      '/api/v1/dataset_heat/actions': { action: 'deprecate', results: [{ fqn: 'iceberg.raw.dead', ok: true }], release: null, mode: null },
    });
    renderPage('/?tab=cleanup');
    await waitFor(() => expect(screen.getByText('iceberg.raw.dead')).toBeInTheDocument());
    expect(screen.getByText('keep tag')).toBeInTheDocument();
    expect(screen.getByText(/usage history covers 30 days/)).toBeInTheDocument();
    expect(screen.getByText('Schedule drop (0)')).toBeDisabled();
    fireEvent.click(screen.getByText('Select all safe (1)'));
    expect(screen.getByText('Schedule drop (1)')).not.toBeDisabled();
    fireEvent.click(screen.getByText('Mark deprecated'));
    await waitFor(() => {
      const post = fetchFn.mock.calls.find((c) => String(c[0]).endsWith('/dataset_heat/actions'));
      expect(post).toBeTruthy();
      expect(JSON.parse(String((post?.[1] as RequestInit).body))).toEqual({ action: 'deprecate', fqns: ['iceberg.raw.dead'] });
    });
  });
});

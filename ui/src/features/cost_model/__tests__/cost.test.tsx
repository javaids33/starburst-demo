import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getFeaturePanels, resetExtensions } from '../../../shell/extensions';
import mod from '../index';
import CostPage from '../Page';
import { CostCardPanel } from '../panel';

const summary = {
  rows: [{ key: 'alice', queries: 3, cost_total_usd: 1.5, cost_cpu_usd: 1, cost_mem_usd: 0.25, cost_scan_usd: 0.25 }],
  allocated: 1.5,
  cluster_cost: 10,
  unallocated: 8.5,
  queries: 3,
  avg_cost: 0.5,
  since: '',
  hours: 1,
  group_by: 'user',
};
const top = { items: [{ query_id: 'q1', user_name: 'alice', end_time: null, cpu_s: 1, wall_s: 1, physical_input_bytes: 1, cost_total_usd: 1.5, sql: 'select 42 from t', catalogs: [] }] };

function mockFetch() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (u: string) => {
      const body = u.includes('/queries/top') ? top : u.includes('/summary') ? summary : u.includes('/queries/q1') ? { cost_total_usd: 0.04, cost_cpu_usd: 0.04, cost_mem_usd: 0, cost_scan_usd: 0 } : {};
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}
const wrap = (el: React.ReactNode, path = '/') => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[path]}>{el}</MemoryRouter>
  </QueryClientProvider>
);

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => vi.unstubAllGlobals());

describe('cost_model ui', () => {
  it('module descriptor', () => {
    expect(mod.id).toBe('cost_model');
    expect(mod.section).toBe('Insights');
    expect(mod.path).toBe('insights/cost');
  });
  it('registers the query.detail panel', () => {
    expect(getFeaturePanels('query.detail').some((p) => p.id === 'cost_model.card')).toBe(true);
    resetExtensions();
  });
  it('shows tiles with unallocated and the allocation note', async () => {
    mockFetch();
    render(wrap(<CostPage />));
    await waitFor(() => expect(screen.getByTestId('unallocated-tile')).toHaveTextContent('$8.50'));
    expect(screen.getByText(/allocation model/i)).toBeInTheDocument();
  });
  it('top queries tab expands SQL on row click', async () => {
    mockFetch();
    render(wrap(<CostPage />, '/?tab=top'));
    const cell = await screen.findByText('q1');
    fireEvent.click(cell);
    expect(await screen.findByTestId('sql-detail')).toHaveTextContent('select 42 from t');
  });
  it('cost card renders for a query id', async () => {
    mockFetch();
    render(wrap(<CostCardPanel queryId="q1" />));
    expect(await screen.findByTestId('cost-card')).toHaveTextContent('$0.04');
  });
});

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getCompletionSources, getTableTabs } from '../../../shell/extensions';
import mod from '../index';
import Page from '../Page';
import { InsightsBody, default as InsightsPanel } from '../InsightsPanel';
import { mayHaveInsights, provide, resetCompleteCache } from '../complete';
import type { Insights } from '../api';

const base: Insights = {
  fqn: 'iceberg.sales_mart.orders',
  k: 3,
  window_days: 90,
  scope: { admin: false, teams: ['Data'], rule: 'queries whose every input table you may read' },
  restricted: false,
  summary: { queries: 120, users: 9, insufficient_data: false },
  joins: [],
  partners: [
    {
      partner: 'iceberg.sales_mart.customer',
      queries: 40,
      users: 14,
      last_seen: null,
      team_users: ['ann', 'bo'],
      conditions: [{ condition: 'custkey = custkey', left_column: 'custkey', right_column: 'custkey', queries: 40, users: 14, last_seen: null, team_users: ['ann'] }],
    },
  ],
  filters: [{ column: 'status', predicate: "status = ?", queries: 30, users: 11, last_seen: null, team_users: [] }],
  columns: [{ column: 'custkey', queries: 80, users: 12 }],
  tools: [{ tool: 'superset', queries: 50, users: 6 }],
  shapes: [{ fingerprint: 'ab', queries: 12, users: 5, last_seen: null, example: 'SELECT * FROM orders WHERE status = ?' }],
};

const wrap = (el: React.ReactElement) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter>{el}</MemoryRouter>
  </QueryClientProvider>
);

function mockFetch(routes: Record<string, unknown>) {
  const fn = vi.fn(async (u: RequestInfo | URL) => {
    const key = Object.keys(routes).find((k) => String(u).includes(k));
    return new Response(JSON.stringify(key ? routes[key] : { detail: 'nf' }), { status: key ? 200 : 404 });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

beforeEach(() => resetCompleteCache());
afterEach(() => vi.unstubAllGlobals());

describe('usage_insights', () => {
  it('registers the table tab, the completion source and an Insights module', () => {
    expect(mod.section).toBe('Insights');
    expect(getTableTabs({ catalog: 'iceberg', schema: 's', table: 't', connector: 'iceberg' }).some((t) => t.id === 'usage_insights')).toBe(true);
    expect(getCompletionSources().some((s) => s.id === 'usage_insights')).toBe(true);
  });

  it('renders joins, filters, columns, tools and shapes with "used by N people"', () => {
    render(<InsightsBody ins={base} />);
    expect(screen.getByTestId('join-partner')).toHaveTextContent('used by 14 people');
    expect(screen.getByTestId('join-condition')).toHaveTextContent('custkey = custkey');
    expect(screen.getByTestId('filter-pattern')).toHaveTextContent('status = ?');
    expect(screen.getByTestId('popular-column')).toHaveTextContent('used by 12 people');
    expect(screen.getByTestId('tool-use')).toHaveTextContent('superset');
    expect(screen.getByTestId('query-shape')).toHaveTextContent('status = ?');
    expect(screen.getByTestId('insights-scope')).toHaveTextContent('3 people');
  });

  it('shows raw SQL only when the API returned it, and explains a restricted table', () => {
    const { rerender } = render(<InsightsBody ins={{ ...base, shapes: [{ ...base.shapes[0], example_raw: "SELECT 1 WHERE s = 'F'", example_user: 'ann' }] }} />);
    expect(screen.getByText(/Original SQL from ann/)).toBeInTheDocument();
    rerender(<InsightsBody ins={{ ...base, restricted: true }} />);
    expect(screen.getByText(/not available for this table/)).toBeInTheDocument();
  });

  it('the tab fetches /usage_insights/tables/{fqn}/insights', async () => {
    const f = mockFetch({ '/usage_insights/tables/iceberg.sales_mart.orders/insights': base });
    render(wrap(<InsightsPanel fqn="iceberg.sales_mart.orders" />));
    await waitFor(() => expect(screen.getByTestId('insights-panel')).toBeInTheDocument());
    expect(String(f.mock.calls[0][0])).toContain('/api/v1/usage_insights/tables/iceberg.sales_mart.orders/insights');
  });

  it('the join finder asks /suggest/joins for two tables', async () => {
    mockFetch({
      '/usage_insights/suggest/joins': { left: 'a.b.orders', right: 'a.b.customer', k: 3, total: 1, items: [{ condition: 'custkey = custkey', left_column: 'custkey', right_column: 'custkey', queries: 7, users: 4, last_seen: null, team_users: [] }] },
    });
    render(wrap(<Page />));
    fireEvent.change(screen.getByLabelText('Left table'), { target: { value: 'a.b.orders' } });
    fireEvent.change(screen.getByLabelText('Right table'), { target: { value: 'a.b.customer' } });
    await waitFor(() => expect(screen.getByText('used by 4 people')).toBeInTheDocument());
    expect(screen.getByText('orders.custkey = customer.custkey')).toBeInTheDocument();
  });
});

describe('editor completion source', () => {
  it('only calls the API in JOIN..ON or WHERE context', async () => {
    expect(mayHaveInsights('SELECT * FROM a ')).toBe(false);
    expect(mayHaveInsights('SELECT * FROM a JOIN b ON ')).toBe(true);
    expect(mayHaveInsights('SELECT * FROM a WHERE ')).toBe(true);
    const f = mockFetch({});
    expect(await provide({ sql: 'SELECT * FROM a', prefix: '' })).toEqual([]);
    expect(f).not.toHaveBeenCalled();
  });

  it('maps API items to completion items carrying a score and caches per context', async () => {
    const f = mockFetch({
      '/usage_insights/suggest': [{ label: 'o.custkey = c.custkey', insert_text: 'o.custkey = c.custkey', detail: 'used by 14 people - 40 queries', kind: 'column', score: 1014 }],
    });
    const sql = 'SELECT * FROM a.b.orders o JOIN a.b.customer c ON ';
    const items = await provide({ sql, prefix: '', cursor: sql.length, catalog: 'a', schema: 'b' });
    expect(items).toEqual([{ label: 'o.custkey = c.custkey', insertText: 'o.custkey = c.custkey', detail: 'used by 14 people - 40 queries', kind: 'column', score: 1014 }]);
    await provide({ sql: sql + 'o.c', prefix: 'o.c', cursor: sql.length + 3, catalog: 'a', schema: 'b' });
    expect(f).toHaveBeenCalledTimes(1);
  });
});

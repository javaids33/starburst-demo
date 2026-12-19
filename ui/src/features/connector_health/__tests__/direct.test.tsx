import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Page from '../Page';
import { pushdownText, pushdownTone, sharePct, unpushedLine, type DirectOverview } from '../direct_model';

if (!('ResizeObserver' in globalThis)) {
  (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const SQL = "select * from postgres.pushdown_demo.orders where lower(region) = 'emea'";

const DIRECT: DirectOverview = {
  window_minutes: 1440,
  top: 5,
  total: 1,
  items: [
    {
      catalog: 'postgres',
      connector: 'postgresql',
      queries: 40,
      rows: 2_000_000,
      bytes: 35_000_000,
      teams: [
        { team: 'marketing', queries: 14, rows: 1_200_000, bytes: 1 },
        { team: 'finance', queries: 3, rows: 800_000, bytes: 1 },
      ],
      tools: [{ tool: 'superset', queries: 14, rows: 1_200_000, bytes: 1 }],
      heaviest: [
        {
          query_id: 'q1', user: 'alice', team: 'finance', tool: 'tableau', rows: 200_000, bytes: 9_000_000,
          output_rows: 100, wall_s: 2.5, end_time: null, query_type: 'SELECT', sql: SQL, repeats: 3, shape_rows: 600_000,
          pushdown_label: 'filter evaluated in Trino',
          pushdown: {
            status: 'unpushed_filter', issues: ['unpushed_filter'],
            scans: [{ table: 'pushdown_demo.orders', filter: 'residual', aggregation: 'none', limit: 'none', join_in_trino: false }],
          },
        },
      ],
      pushdown_summary: { analysed: 1, by_status: { unpushed_filter: 1 }, unpushed: 1 },
      suggestions: [{ kind: 'unpushed_filter', text: '1 of the 1 heaviest queries filter in Trino after pulling 600.0K rows.' }],
    },
  ],
};

function mockApi() {
  const fetchMock = vi.fn(async (u: string) => {
    if (String(u).includes('/connector_health/direct')) return new Response(JSON.stringify(DIRECT), { status: 200 });
    if (String(u).includes('/series')) return new Response(JSON.stringify({ catalog: 'x', minutes: 60, items: [] }), { status: 200 });
    return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe('direct model', () => {
  it('tones and labels pushdown statuses', () => {
    expect(pushdownTone('pushed')).toBe('success');
    expect(pushdownTone('unpushed_aggregation')).toBe('danger');
    expect(pushdownTone('full_scan')).toBe('warn');
    expect(pushdownTone('unavailable')).toBe('muted');
    expect(pushdownText('unpushed_filter')).toBe('Filter in Trino');
    expect(pushdownText(null)).toBe('Not analysed');
  });
  it('computes shares and the unpushed line', () => {
    expect(sharePct(1, 4)).toBe(25);
    expect(sharePct(5, 0)).toBe(0);
    expect(unpushedLine({ analysed: 0, by_status: {}, unpushed: 0 })).toBe('—');
    expect(unpushedLine({ analysed: 5, by_status: {}, unpushed: 3 })).toBe('3 of 5');
  });
});

describe('Direct connections tab', () => {
  it('shows pulled load, team and tool bars, suggestions and the pushdown verdict', async () => {
    const fetchMock = mockApi();
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Page />
      </QueryClientProvider>,
    );
    await userEvent.click(screen.getByRole('tab', { name: 'Direct connections' }));
    const sec = await waitFor(() => {
      const el = document.querySelector('[data-direct-catalog="postgres"]') as HTMLElement | null;
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    expect(within(sec).getByText('postgresql')).toBeInTheDocument();
    expect(within(sec).getByText('1 of 1')).toBeInTheDocument();
    expect(within(sec).getByText(/filter in Trino after pulling 600.0K rows/)).toBeInTheDocument();
    expect(within(sec).getByLabelText('Load by team')).toHaveTextContent('marketing');
    expect(within(sec).getByLabelText('Load by client tool')).toHaveTextContent('superset');
    expect(within(sec).getByText('Filter in Trino')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/connector_health/direct'))).toBe(true);
  });
});

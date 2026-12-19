import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';

const board = {
  items: [
    { app_name: 'orders', workload_type: 'prod_app', queries: 10, failures: 3, last_query_at: null, status: 'red', incidents: [] },
    { app_name: 'sales', workload_type: 'dashboard', queries: 4, failures: 0, last_query_at: null, status: 'green', incidents: [] },
  ],
  total: 2,
};
const incident = {
  id: 1, severity: 'critical', title: 'orders failing: X', status: 'open', count: 3,
  detail: { affected_users: ['alice'], tables: ['iceberg.s.t'] },
  opened_at: new Date().toISOString(), last_seen_at: new Date().toISOString(),
};

afterEach(() => vi.unstubAllGlobals());

describe('workload_impact', () => {
  it('registers in Observability', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/workload-health');
  });
  it('renders status tiles and incidents', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        new Response(JSON.stringify(String(url).includes('status-board') ? board : { items: [incident], total: 1 }), {
          status: 200,
        }),
      ),
    );
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <Page />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText('orders failing: X')).toBeInTheDocument());
    expect(screen.getByText('red')).toBeInTheDocument();
    expect(screen.getByText('green')).toBeInTheDocument();
  });
});

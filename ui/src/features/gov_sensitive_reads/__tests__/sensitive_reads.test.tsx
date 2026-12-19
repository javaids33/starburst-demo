import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (u: string) => {
      const key = Object.keys(routes).find((k) => String(u).includes(k));
      const body = key ? routes[key] : { items: [], total: 0 };
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}
const wrap = (el: React.ReactElement) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter>{el}</MemoryRouter>
  </QueryClientProvider>
);
class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}
beforeEach(() => vi.stubGlobal('ResizeObserver', RO));
afterEach(() => vi.unstubAllGlobals());

const summary = {
  group_by: 'user',
  items: [{ key: 'alice', reads: 3, queries: 2, users: 1, rows_read: 120, last_read: '2026-12-01T00:00:00Z' }],
  total: 1,
  totals: { reads: 3, queries: 2, users: 1, rows_read: 120 },
  stacks: [{ key: '2026-12-01', stack: 'dbt', reads: 3 }],
};

describe('gov_sensitive_reads', () => {
  it('declares a Governance module', () => {
    expect(mod.section).toBe('Governance');
    expect(mod.path).toBe('governance/sensitive-reads');
  });
  it('shows the header-mode banner and top users', async () => {
    mockFetch({
      '/settings/public': { auth_mode: 'header' },
      '/gov_sensitive_reads/summary': summary,
      '/features': [],
    });
    render(wrap(<Page />));
    await waitFor(() => expect(screen.getByText(/Identity is self-asserted/)).toBeInTheDocument());
    await waitFor(() => expect(screen.getAllByText('alice').length).toBeGreaterThan(0));
  });
  it('hides the banner in session mode', async () => {
    mockFetch({ '/settings/public': { auth_mode: 'session' }, '/gov_sensitive_reads/summary': summary, '/features': [] });
    render(wrap(<Page />));
    await waitFor(() => expect(screen.getAllByText('alice').length).toBeGreaterThan(0));
    expect(screen.queryByText(/Identity is self-asserted/)).toBeNull();
  });
  it('explains empty charts and lays tiles in a 4-column grid', async () => {
    mockFetch({
      '/settings/public': { auth_mode: 'session' },
      '/gov_sensitive_reads/summary': { group_by: 'day', items: [], total: 0, totals: { reads: 0, queries: 0, users: 0, rows_read: 0 }, stacks: [] },
      '/features': [],
    });
    const { container } = render(wrap(<Page />));
    await waitFor(() => expect(screen.getAllByText(/no tagged column has been queried/).length).toBe(2));
    expect((container.querySelector('.sk-tiles') as HTMLElement).style.gridTemplateColumns).toContain('repeat(4');
  });
});

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';
import { checkLink, editorLink } from '../api';

const rec = {
  fingerprint: 'fp1', sample_sql: 'select 1', runs: 6, active_days: 6, last_run: '2026-01-01T00:00:00Z',
  median_hour: 9, avg_wall_s: 1, cpu_s_total: 2, daily: true, series: [1, 1, 1, 1, 1, 1, 0], suggested_cron: '0 9 * * *',
};

function mockFetch(installed: string[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (u: string) => {
      const url = String(u);
      let body: unknown = { items: [], total: 0 };
      if (url.includes('/features')) body = installed.map((id) => ({ id, title: id, status: 'ok' }));
      else if (url.includes('me/recurring')) body = { items: [rec], total: 1 };
      else if (url.includes('/users')) body = { items: [{ user: 'alice', queries: 8, cpu_s: 1, wall_s: 1, scan_bytes: 1, failure_rate: 0.125, last_seen: null, top_source: 'dbt', workload_type: 'dashboard' }, { user: 'svc.pricing', queries: 2, cpu_s: 1, wall_s: 1, scan_bytes: 1, failure_rate: 0, last_seen: null, top_source: 'app', workload_type: 'prod_app' }], total: 2 };
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}
const wrap = (path: string) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[path]}>
      <Page />
    </MemoryRouter>
  </QueryClientProvider>
);
afterEach(() => vi.unstubAllGlobals());

describe('user_profile', () => {
  it('declares an Insights module', () => {
    expect(mod.section).toBe('Insights');
    expect(mod.path).toBe('insights/users/*');
  });
  it('builds links', () => {
    expect(checkLink('a b')).toBe('/checks/from-query?fingerprint=a%20b');
    expect(editorLink('select 1')).toBe('/query?sql=select%201');
  });
  it('lists users', async () => {
    mockFetch([]);
    render(wrap('/'));
    await waitFor(() => expect(screen.getByText('alice')).toBeInTheDocument());
  });
  it('shows workload column and filters by workload type', async () => {
    mockFetch([]);
    render(wrap('/'));
    await waitFor(() => expect(screen.getByText('svc.pricing')).toBeInTheDocument());
    expect(screen.getByRole('link', { name: 'prod_app' })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Workload type'), { target: { value: 'dashboard' } });
    expect(screen.queryByText('svc.pricing')).toBeNull();
    expect(screen.getByText('alice')).toBeInTheDocument();
  });
  it('shows Schedule check only when profile_to_check is installed', async () => {
    mockFetch([]);
    const { unmount } = render(wrap('/mine'));
    await waitFor(() => expect(screen.getByText('Open in editor')).toBeInTheDocument());
    expect(screen.queryByText('Schedule check')).toBeNull();
    unmount();
    mockFetch(['profile_to_check']);
    render(wrap('/mine'));
    await waitFor(() => expect(screen.getByText('Schedule check')).toBeInTheDocument());
  });
});

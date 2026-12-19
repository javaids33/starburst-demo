import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';

const job = {
  kind: 'job', name: 'nightly_mv', target_fqn: 'iceberg.s.t', last_status: 'failed', last_run_at: new Date().toISOString(),
  last_success_at: null, last_error: 'boom', p50_duration_s: 3, p95_duration_s: 9, success_rate_7d: 0.33, runs_7d: 3,
  consecutive_failures: 2, recent_durations: [1, 2, 3], next_run: null,
};

afterEach(() => vi.unstubAllGlobals());

function renderPage() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('refresh_history', () => {
  it('registers in Observability', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/refreshes');
  });
  it('lists jobs', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ items: [job], total: 1 }), { status: 200 })));
    renderPage();
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Refresh history' })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText('nightly_mv')).toBeInTheDocument());
  });
  it('labels the status filter and renders mv kind', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ items: [{ ...job, kind: 'mv', name: 'mv.iceberg.s.t' }], total: 1 }), { status: 200 })));
    renderPage();
    await waitFor(() => expect(screen.getByText('mv.iceberg.s.t')).toBeInTheDocument());
    expect(screen.getByText('mv')).toBeInTheDocument();
    expect(screen.getAllByText('Status').length).toBeGreaterThan(0);
    expect(screen.queryByText('Failed only', { selector: 'label' })).toBeNull();
  });
  it('shows empty state with no sources', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 })));
    renderPage();
    await waitFor(() => expect(screen.getByText('No runs found')).toBeInTheDocument());
  });
});

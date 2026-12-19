import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import mod from '../index';
import Page from '../Page';

const incident = {
  id: 1, fqn: 'iceberg.s.t', kind: 'write_failed', severity: 'warning', title: 'Write to iceberg.s.t failed',
  detail: {}, dedup_key: 'write:iceberg.s.t', status: 'open', source_feature: 'incidents',
  opened_at: new Date().toISOString(), last_seen_at: new Date().toISOString(), count: 2,
  acked_by: null, resolved_at: null, resolution: null,
};

afterEach(() => vi.unstubAllGlobals());

describe('incidents', () => {
  it('registers in Observability', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/incidents');
  });
  it('lists incidents', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ items: [incident], total: 1 }), { status: 200 })),
    );
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <Page />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Incidents' })).toBeInTheDocument());
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
  });
});

describe('incident drawer links', () => {
  it('links runs and shows the full error', async () => {
    const { default: IncidentDrawer } = await import('../IncidentDrawer');
    const err = 'node x failed: ' + 'y'.repeat(400) + ' Column s.acctbal cannot be resolved';
    const inc = {
      ...incident, kind: 'run_failed',
      detail: { run_id: 'r1', target_type: 'dag', target_id: 'd1', error: err },
      related: [{ id: 2, kind: 'refresh_failed', title: 'refresh failed', fqn: 'a.b.c' }],
      impact: [{ fqn: 'iceberg.s.v', distance: 1 }],
    };
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(inc), { status: 200 })));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <IncidentDrawer id={1} onClose={() => undefined} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const link = await screen.findByRole('link', { name: 'Run r1' });
    expect(link).toHaveAttribute('href', '/workflows/dags/d1/runs/r1');
    expect(screen.getByTestId('incident-error').textContent).toContain('cannot be resolved');
    expect(screen.getByRole('link', { name: 'iceberg.s.v' })).toBeInTheDocument();
    expect(screen.getByText('refresh failed')).toBeInTheDocument();
  });
});

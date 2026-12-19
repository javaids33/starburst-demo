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

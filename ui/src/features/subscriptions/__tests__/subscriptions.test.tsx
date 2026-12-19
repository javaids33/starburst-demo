import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getFeaturePanels, getTableBadges } from '../../../shell/extensions';
import mod from '../index';
import { describeSub, fqnOf, type Sub } from '../model';
import Page from '../Page';
import { SubscribePanel } from '../SubscribePanel';

const sub: Sub = {
  id: 3, subject_fqn: 'iceberg.s.v', subscriber: 'u', channel_id: null, include_upstream: true,
  kinds: [], min_severity: 'info', created_at: '2026-01-01T00:00:00Z',
};

function wrap(node: React.ReactNode) {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>
  );
}

function stub(items: Sub[]) {
  const calls: { method: string; path: string }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const method = (init?.method ?? 'GET').toUpperCase();
      calls.push({ method, path: new URL(String(input), 'http://x').pathname });
      return new Response(JSON.stringify(method === 'GET' ? { items, total: items.length } : sub), { status: 200 });
    }),
  );
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

describe('subscriptions', () => {
  it('registers module, badge and sidebar panel', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/subscriptions');
    expect(getTableBadges().some((b) => b.id === 'subscriptions.badge')).toBe(true);
    expect(getFeaturePanels('table.sidebar').some((p) => p.id === 'subscriptions.panel')).toBe(true);
  });

  it('helpers', () => {
    expect(fqnOf({ catalog: 'Iceberg', schema: 'S', table: 'T' })).toBe('iceberg.s.t');
    expect(describeSub(sub)).toContain('upstream');
  });

  it('panel subscribes when not subscribed', async () => {
    const calls = stub([]);
    render(wrap(<SubscribePanel catalog="iceberg" schema="s" table="v" />));
    fireEvent.click(await screen.findByRole('button', { name: 'Subscribe' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/subscriptions/subs')).toBe(true));
  });

  it('panel unsubscribes when subscribed', async () => {
    const calls = stub([sub]);
    render(wrap(<SubscribePanel catalog="iceberg" schema="s" table="v" />));
    fireEvent.click(await screen.findByRole('button', { name: 'Unsubscribe' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path.endsWith('/subs/3'))).toBe(true));
  });

  it('page lists subscriptions', async () => {
    stub([sub]);
    render(wrap(<Page />));
    await waitFor(() => expect(screen.getByRole('heading', { name: 'My subscriptions' })).toBeInTheDocument());
  });
});

describe('subscriptions status columns', () => {
  it('shows state, incident link and last notified', async () => {
    stub([{ ...sub, state: 'upstream_failed', cause_path: ['iceberg.s.t', 'iceberg.s.v'],
      incident: { id: 7, fqn: 'iceberg.s.t', kind: 'write_failed', severity: 'warning', title: 'x' },
      last_notified_at: '2026-01-01T00:00:00Z', last_incident_id: 7 }]);
    render(wrap(<Page />));
    const link = await screen.findByRole('link', { name: /Upstream iceberg.s.t: write_failed/ });
    expect(link.getAttribute('href')).toContain('id=7');
    expect(screen.getByText('Last notified')).toBeTruthy();
  });
});

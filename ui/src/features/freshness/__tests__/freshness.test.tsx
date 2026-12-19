import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getTableBadges, resetExtensions } from '../../../shell/extensions';
import { FreshnessBadge } from '../Badge';
import { ageTone, slaTone } from '../lib';
import mod from '../index';

const table = { catalog: 'iceberg', schema: 'demo', table: 't', connector: 'iceberg' };
const iso = (h: number) => new Date(Date.now() - h * 3600_000).toISOString();

function mockFetch(routes: Record<string, unknown | (() => Response)>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      for (const [k, v] of Object.entries(routes)) {
        if (url.includes(k)) {
          if (typeof v === 'function') return (v as () => Response)();
          return new Response(JSON.stringify(v), { status: 200 });
        }
      }
      return new Response('{"detail":"nope"}', { status: 404 });
    }),
  );
}
const wrap = () => (
  <QueryClientProvider client={new QueryClient()}>
    <FreshnessBadge table={table} />
  </QueryClientProvider>
);

describe('freshness', () => {
  beforeEach(() => resetExtensions());
  afterEach(() => vi.unstubAllGlobals());

  it('tones follow 24h / 72h thresholds', () => {
    expect(ageTone(60)).toBe('success');
    expect(ageTone(24 * 60)).toBe('warn');
    expect(ageTone(71 * 60)).toBe('warn');
    expect(ageTone(72 * 60)).toBe('danger');
    expect(ageTone(null)).toBe('muted');
    expect(slaTone('breached')).toBe('danger');
    expect(slaTone('unknown')).toBeNull();
  });

  it('badge shows relative time with age colour', async () => {
    mockFetch({ '/freshness/iceberg/demo/t': { last_data_change_at: iso(3), last_writer: 'alice' }, '/features': [] });
    render(wrap());
    const b = await screen.findByTestId('freshness-badge');
    expect(b).toHaveTextContent('refreshed 3h ago');
    expect(b).toHaveAttribute('data-tone', 'success');
  });

  it('badge goes red when old and follows the SLA status when installed', async () => {
    mockFetch({
      '/freshness/iceberg/demo/t': { last_data_change_at: iso(100) },
      '/features': [{ id: 'freshness_sla', title: 'SLA', status: 'ok' }],
      '/freshness_sla/status': { items: [{ fqn: 'iceberg.demo.t', state: 'at_risk' }] },
    });
    render(wrap());
    await waitFor(() => expect(screen.getByTestId('freshness-badge')).toHaveAttribute('data-tone', 'warn'));
  });

  it('badge renders nothing for untracked tables', async () => {
    mockFetch({ '/features': [] });
    const { container } = render(wrap());
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    expect(container.querySelector('[data-testid="freshness-badge"]')).toBeNull();
  });

  it('module metadata and badge registration', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/freshness');
    resetExtensions();
    expect(getTableBadges()).toHaveLength(0);
  });
});

describe('freshness page helpers', () => {
  it('builds the catalog link', async () => {
    const { tableHref } = await import('../lib');
    expect(tableHref({ catalog: 'iceberg', schema: 'acme', table: 'a b' })).toBe('/catalogs/iceberg/acme/a%20b');
  });
});

import { PAGE_SIZE, staleParam } from '../lib';

describe('freshness list defaults', () => {
  it('stale filter defaults to > 24h and "all" disables it', () => {
    expect(staleParam('')).toBe('1440');
    expect(staleParam('all')).toBeUndefined();
    expect(staleParam('60')).toBe('60');
    expect(PAGE_SIZE).toBeGreaterThan(0);
  });
});

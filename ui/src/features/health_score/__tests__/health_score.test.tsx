import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getTableBadges } from '../../../shell/extensions';
import { HealthBadge } from '../Badge';
import { scoreTone } from '../lib';
import mod from '../index';

const table = { catalog: 'iceberg', schema: 'demo', table: 'T', connector: 'iceberg' };

function mockFetch(status: number, body: unknown) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status })));
}
const wrap = () => (
  <QueryClientProvider client={new QueryClient()}>
    <HealthBadge table={table} />
  </QueryClientProvider>
);

describe('health_score', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('tones and module declaration', () => {
    expect(scoreTone(95)).toBe('success');
    expect(scoreTone(75)).toBe('warn');
    expect(scoreTone(40)).toBe('danger');
    expect(mod.section).toBe('Observability');
    expect(getTableBadges().some((b) => b.id === 'health_score')).toBe(true);
  });

  it('renders a score pill with a tooltip', async () => {
    mockFetch(200, {
      fqn: 'iceberg.demo.t', score: 91.4, freshness_score: 100, quality_score: 100, reliability_score: 60,
      usage_weight: 1, flags: ['no_sla'], computed_at: '2026-01-01T00:00:00Z',
    });
    render(wrap());
    const el = await screen.findByTestId('health-badge');
    expect(el).toHaveTextContent('health 91');
    expect(el.getAttribute('data-tone')).toBe('success');
    expect(el.getAttribute('title')).toContain('no_sla');
  });

  it('renders nothing when the table has no score', async () => {
    mockFetch(404, { detail: 'none' });
    render(wrap());
    await waitFor(() => expect(screen.queryByTestId('health-badge')).toBeNull());
  });
});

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

describe('health_score page', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('filters server side and opens a drawer with history and flags', async () => {
    const { default: Page } = await import('../Page');
    const { MemoryRouter } = await import('react-router-dom');
    const { fireEvent } = await import('@testing-library/react');
    const snap = {
      fqn: 'iceberg.acme.exec_kpi', score: 44, freshness_score: 60, quality_score: 70, reliability_score: 0,
      usage_weight: 1, flags: ['upstream_breached'], computed_at: '2026-01-01T00:00:00Z',
      details: { sla_state: 'ok', upstream_breached: ['iceberg.acme.src'], open_incident: false },
    };
    const urls: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (u: RequestInfo | URL) => {
      const url = String(u);
      urls.push(url);
      let body: unknown = { items: [snap], total: 1 };
      if (url.includes('/settings')) body = { weights: { freshness: 0.4, quality: 0.4, reliability: 0.2 } };
      else if (url.includes('/history')) body = { items: [{ ...snap, score: 44 }, { ...snap, score: 88 }] };
      else if (url.includes('/tables/')) body = snap;
      return new Response(JSON.stringify(body), { status: 200 });
    }));
    render(
      <MemoryRouter><QueryClientProvider client={new QueryClient()}><Page /></QueryClientProvider></MemoryRouter>,
    );
    expect(screen.getByRole('button', { name: 'Toggle sort order' })).toHaveTextContent('Sort: worst first');
    fireEvent.change(screen.getByLabelText('Filter tables'), { target: { value: 'acme' } });
    await waitFor(() => expect(urls.some((u) => u.includes('leaderboard') && u.includes('q=acme'))).toBe(true));
    const cell = await screen.findByText('iceberg.acme.exec_kpi');
    fireEvent.click(cell);
    const drawer = await screen.findByTestId('health-drawer');
    expect(drawer).toHaveTextContent('upstream_breached');
    expect(drawer).toHaveTextContent('iceberg.acme.src');
    expect(await screen.findByTestId('health-history')).toHaveTextContent('44 -> 88');
  });
});

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getFeaturePanels } from '../../../shell/extensions';
import { causeText } from '../Evidence';
import mod from '../index';
import Page from '../Page';
import { AnomalyPanel } from '../panel';

const anomaly = {
  id: 1, query_id: 'q1', fingerprint: 'fp', user_name: 'bob', direction: 'slower', wall_s: 40, baseline_median: 10,
  ratio: 4, zscore: 30, cause: 'queueing', severity: 'high', detected_at: new Date().toISOString(),
  acknowledged_by: null, acknowledged_at: null,
  cause_details: { primary: 'queueing', matches: [{ cause: 'queueing', queued_s: 25, baseline_queued_s: 0.1, resource_group: 'global' }] },
};

function wrap(el: JSX.Element) {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{el}</MemoryRouter>
    </QueryClientProvider>
  );
}
afterEach(() => vi.unstubAllGlobals());

describe('anomalies', () => {
  it('registers in Insights and as a query.detail panel', () => {
    expect(mod.section).toBe('Insights');
    expect(mod.path).toBe('insights/anomalies');
    expect(getFeaturePanels('query.detail').some((p) => p.id === 'anomalies.panel')).toBe(true);
  });
  it('lists anomalies with cause and ratio', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ items: [anomaly], total: 1 }), { status: 200 })));
    render(wrap(<Page />));
    await waitFor(() => expect(screen.getByText('4.0x')).toBeInTheDocument());
    expect(screen.getAllByText('queueing').length).toBeGreaterThan(0);
    expect(screen.getAllByText('slower').length).toBeGreaterThan(0);
  });
  it('panel renders evidence for an anomalous query and nothing otherwise', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ anomaly, baseline: null, runs: [] }), { status: 200 })),
    );
    render(wrap(<AnomalyPanel queryId="q1" />));
    await waitFor(() => expect(screen.getByTestId('anomaly-panel')).toBeInTheDocument());
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"nope"}', { status: 404 })));
    const { container } = render(wrap(<AnomalyPanel queryId="q2" />));
    await new Promise((r) => setTimeout(r, 50));
    expect(container.querySelector('[data-testid="anomaly-panel"]')).toBeNull();
  });
  it('describes causes', () => {
    expect(causeText({ cause: 'plan_change', plan_hash: 'a', baseline_plan_hash: 'b' })).toContain('differs');
    expect(causeText({ cause: 'unknown' })).toContain('No single cause');
  });
});

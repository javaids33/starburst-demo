import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getFeaturePanels } from '../../../shell/extensions';
import { MvGroupPanel } from '../panel';
import mod from '../index';
import Page from '../Page';
import { depths } from '../StatusTree';
import type { StatusNode } from '../api';

const group = {
  id: 1, name: 'g', target_mv_id: 5, target_fqn: 'iceberg.marts.final', hold_until_fresh: true, dag_id: 'd',
  dag_name: 'mvg_g', team: null, description: null, updated_at: '2026-01-01T00:00:00Z',
};
const node = (mv: string, icon: StatusNode['icon'], extra: Partial<StatusNode> = {}): StatusNode => ({
  mv, mv_id: 1, state: null, icon, parents: [], is_target: false, hold_reason: null, ...extra,
});
const status = {
  group, run: { run_id: 'r', state: 'failed', started_at: '2026-01-01T00:00:00Z', finished_at: null },
  nodes: [
    node('iceberg.marts.final', 'held', { is_target: true, parents: ['iceberg.marts.s1', 'iceberg.marts.s2'] }),
    node('iceberg.marts.s1', 'ok'),
    node('iceberg.marts.s2', 'failed', { stale: true, last_refreshed_at: null, last_refresh_state: 'failed' }),
  ],
  dag_id: 'd',
  hold_reason: 'held: upstream iceberg.marts.s2 failed at 2026-01-01T00:00:00+00:00: boom',
};
const plan = {
  group_id: 1, target: 'iceberg.marts.final', order: ['iceberg.marts.s2', 'iceberg.marts.final'],
  refresh: [{ mv: 'iceberg.marts.s2', reason: 'stale' }, { mv: 'iceberg.marts.final', reason: 'target is stale' }],
  skipped: [{ mv: 'iceberg.marts.s1', reason: 'skipped: fresh' }],
};

function stub() {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const p = new URL(String(input), 'http://localhost').pathname;
    let body: unknown = { items: [], total: 0 };
    if (p.endsWith('/groups/for_mv/5') || p.endsWith('/mv_groups/groups')) body = { items: [group], total: 1 };
    if (p.endsWith('/status')) body = status;
    if (p.endsWith('/plan')) body = plan;
    return new Response(JSON.stringify(body), { status: 200 });
  }));
}
const wrap = (el: JSX.Element) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter>{el}</MemoryRouter>
  </QueryClientProvider>
);
afterEach(() => vi.unstubAllGlobals());

describe('mv_groups', () => {
  it('registers the page under Workflows and the mv.detail panel', () => {
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/mv-groups');
    expect(getFeaturePanels('mv.detail').some((p) => p.id === 'mv_groups.panel')).toBe(true);
  });
  it('computes tree depth from the target', () => {
    expect(depths(status.nodes)).toEqual({
      'iceberg.marts.final': 0, 'iceberg.marts.s1': 1, 'iceberg.marts.s2': 1,
    });
  });
  it('panel shows the upstream tree, status icons and hold reason', async () => {
    stub();
    render(wrap(<MvGroupPanel mvId={5} mvFqn="iceberg.marts.final" />));
    await waitFor(() => expect(screen.getByTestId('mvg-tree')).toBeInTheDocument());
    expect(screen.getByLabelText('failed')).toBeInTheDocument();
    expect(screen.getByLabelText('held')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('held: upstream iceberg.marts.s2 failed');
  });
  it('panel renders nothing when the MV is in no group', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 })));
    const { container } = render(wrap(<MvGroupPanel mvId={9} />));
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(container.querySelector('[data-testid="mvg-panel"]')).toBeNull();
  });
  it('page lists groups and shows the plan with skipped-fresh reasons', async () => {
    stub();
    render(wrap(<Page />));
    const cell = await screen.findByText('g');
    cell.click();
    await waitFor(() => expect(screen.getByText('skipped: fresh')).toBeInTheDocument());
    expect(screen.getByText('Refresh stale')).toBeInTheDocument();
    expect(await screen.findByText(/stale . never refreshed/)).toBeInTheDocument();
    expect(screen.getByText('last refresh failed')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /view run/ })).toHaveAttribute('href', '/workflows/dags/d/runs/r');
  });
});

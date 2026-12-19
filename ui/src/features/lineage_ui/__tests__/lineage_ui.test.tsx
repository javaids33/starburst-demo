import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getTableTabs } from '../../../shell/extensions';
import mod from '../index';
import { analyzeBroken, catalogHref, neighbours, editorHref, freshTone, type LGraph, type LNode } from '../lib';
import Page from '../Page';

class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const iso = (h: number) => new Date(Date.now() - h * 3600_000).toISOString();
const node = (id: string, over: Partial<LNode> = {}): LNode => ({
  id, kind: 'table', last_write_at: null, last_refreshed_at: iso(1), owner: 'alice', team: 'data',
  open_incidents: [], last_run_state: 'succeeded', last_run: null, health_score: null, ...over,
});
const edge = (src: string, dst: string) => ({ src, dst, edge_type: 'write', run_count: 3, last_query_id: 'q1', stale: false });

const STG = 'iceberg.demo.stg';
const MARTS = 'iceberg.demo.marts';
const KPI = 'iceberg.demo.kpi';
const graph: LGraph = {
  root: MARTS,
  truncated: false,
  nodes: [
    node(STG, { last_run_state: 'failed', owner: 'alice', open_incidents: [{ id: 1, fqn: STG, kind: 'job_failed', severity: 'critical', title: 'stg load failed', status: 'open', opened_at: iso(1) }] }),
    node(MARTS, { owner: 'bob' }),
    node(KPI, { kind: 'view' }),
  ],
  edges: [edge(STG, MARTS), edge(MARTS, KPI)],
};

function mockApi(g: LGraph = graph) {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.includes('/lineage_ui/decorated')) return new Response(JSON.stringify(g), { status: 200 });
    if (url.includes('/lineage/columns')) return new Response(JSON.stringify({ items: [{ dst_col: 'revenue' }] }), { status: 200 });
    return new Response('{"detail":"nope"}', { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}
const renderPage = (url: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[url]}>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('lineage_ui lib', () => {
  it('neighbours lists direct upstream and downstream', () => {
    const n = neighbours(MARTS, graph.nodes, graph.edges);
    expect(n.builtFrom.map((x) => x.id)).toEqual([STG]);
    expect(n.usedBy.map((x) => x.id)).toEqual([KPI]);
  });
  it('freshness tones', () => {
    expect(freshTone(iso(1))).toBe('success');
    expect(freshTone(iso(30))).toBe('warn');
    expect(freshTone(iso(100))).toBe('muted');
    expect(freshTone(null)).toBe('muted');
  });
  it('broken analysis finds root causes first and tints descendants', () => {
    const a = analyzeBroken(graph.nodes, graph.edges);
    expect(a.causes[0]).toBe(STG);
    expect([...a.tinted].sort()).toEqual([KPI, MARTS]);
    expect(a.rootCauses.has(STG)).toBe(true);
  });
  it('a broken node downstream of another is not a root cause but is listed after', () => {
    const ns = graph.nodes.map((n) => (n.id === KPI ? { ...n, last_run_state: 'failed' } : n));
    const a = analyzeBroken(ns, graph.edges);
    expect(a.causes).toEqual([STG, KPI]);
    expect(a.rootCauses.has(KPI)).toBe(false);
  });
  it('hrefs', () => {
    expect(catalogHref(STG)).toBe('/catalogs/iceberg/demo/stg');
    expect(editorHref(STG)).toContain('/query?sql=');
  });
});

describe('lineage_ui page', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', RO);
  });
  afterEach(() => vi.unstubAllGlobals());

  it('deep link renders the graph, failing ring, and side panel for the root', async () => {
    const f = mockApi();
    renderPage(`/?root=${MARTS}`);
    await waitFor(() => expect(screen.getByTestId(`lin-node-${STG}`)).toBeInTheDocument());
    expect(screen.getByTestId(`lin-node-${KPI}`)).toBeInTheDocument();
    expect(screen.getByTestId(`lin-node-${STG}`)).toHaveAttribute('data-failed', 'true');
    expect(screen.getByTestId(`lin-node-${MARTS}`)).toHaveAttribute('data-failed', 'false');
    expect(String(f.mock.calls[0][0])).toContain('root=' + encodeURIComponent(MARTS));
    const side = await screen.findByTestId('lineage-side');
    expect(side).toHaveTextContent('bob');
    expect(side).toHaveTextContent('Open in catalog');
    expect(screen.getByTestId(`lin-node-${MARTS}`)).toHaveAttribute('data-selected', 'true');
  });

  it('side panel shows built from, used by, serving version and definition link', async () => {
    mockApi({ ...graph, nodes: graph.nodes.map((n) => (n.id === MARTS ? { ...n, kind: 'mv', serving_version: 5 } : n)) });
    renderPage(`/?root=${MARTS}`);
    const side = await screen.findByTestId('lineage-side');
    expect(screen.getByTestId('lin-built-from')).toHaveTextContent('stg');
    expect(screen.getByTestId('lin-used-by')).toHaveTextContent('kpi');
    expect(side).toHaveTextContent('v5');
    expect(side).toHaveTextContent('View definition');
  });

  it('clicking a node opens its panel with owner and incidents', async () => {
    mockApi();
    renderPage(`/?root=${MARTS}`);
    const stg = await screen.findByTestId(`lin-node-${STG}`);
    fireEvent.click(stg);
    await waitFor(() => expect(screen.getByTestId('lineage-side')).toHaveTextContent('stg load failed'));
    expect(screen.getByTestId('lineage-side')).toHaveTextContent('alice');
  });

  it('broken flows only tints descendants and lists root causes', async () => {
    mockApi();
    renderPage(`/?root=${MARTS}&broken=1`);
    await waitFor(() => expect(screen.getByTestId(`lin-node-${KPI}`)).toHaveAttribute('data-tinted', 'true'));
    expect(screen.getByTestId(`lin-node-${MARTS}`)).toHaveAttribute('data-tinted', 'true');
    expect(screen.getByTestId(`lin-node-${STG}`)).toHaveAttribute('data-tinted', 'false');
    expect(screen.getByTestId('root-causes')).toHaveTextContent(STG);
  });

  it('warns when the graph is truncated', async () => {
    mockApi({ ...graph, truncated: true });
    renderPage(`/?root=${MARTS}`);
    expect(await screen.findByTestId('cap-warning')).toBeInTheDocument();
  });

  it('prompts for a table without a root', () => {
    mockApi();
    renderPage('/');
    expect(screen.getByText('Pick a table')).toBeInTheDocument();
  });
});

describe('lineage_ui module', () => {
  it('declares section/path and registers a Lineage table tab', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/lineage');
    const tabs = getTableTabs({ catalog: 'c', schema: 's', table: 't', connector: 'iceberg' });
    expect(tabs.some((t) => t.id === 'lineage_ui' && t.label === 'Lineage')).toBe(true);
  });
});

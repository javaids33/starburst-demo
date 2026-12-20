import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import Page from '../Page';
import { SEED_SUFFIX, fmtSecs, hasSeeded, heatShade, shortSql, splitSeeded } from '../model';
import type { Point } from '../types';

const info = (id: string, title: string) => ({ id, title, definition: `${title} definition.`, source: `${id} source` });

const win = { days: 7, since: '2026-12-12T00:00:00Z', bucket: 'day' as const };

const queryPlane = {
  tab: 'query',
  window: win,
  metrics: {
    failure_rate: { ...info('failure_rate', 'Failure rate and top error codes'), totals: { queries: 100, failed: 22, canceled: 0, user_errors: 20, system_errors: 2, denied: 0, rate: 0.22 }, series: [{ t: '2026-12-18', rate: 0.2 }], top_errors: [{ error_code: 'TABLE_NOT_FOUND', error_type: 'USER_ERROR', n: 15 }] },
    queue_wait: { ...info('queue_wait', 'Queue wait p50 / p95 / p99'), overall: { p50: 0.0005, p95: 0.4, p99: 12, n: 100 }, series: [], resolution: 'log buckets' },
    plan_vs_exec: { ...info('plan_vs_exec', 'Planning versus execution time'), overall: { queued_s: 0.1, planning_s: 0.2, execution_s: 2, planning_share: 0.09 }, series: [] },
    cost_by_dim: { ...info('cost_by_dim', 'CPU and scan cost by user, team or group'), dim: 'user', rows: [{ key: 'ana', queries: 50, cpu_s: 7200, cpu_hours: 2, scan_bytes: 4096, cpu_share: 0.6, scan_share: 0.5 }] },
    scan_efficiency: { ...info('scan_efficiency', 'Scan efficiency'), overall_bytes_per_row_returned: 208, by_user: [{ key: 'admin', queries: 4, scan_bytes: 1000, scan_rows: 100, out_rows: 1, bytes_per_row_returned: 1000, rows_scanned_per_row_returned: 100 }], by_tool: [] },
    write_footprint: { ...info('write_footprint', 'Write footprint'), total_written_bytes: 900, by_table: [{ fqn: 'iceberg.s.out', writes: 2, written_bytes: 900, written_rows: 9 }], by_team: [{ team: 'data-eng', writes: 2, written_bytes: 900, written_rows: 9 }] },
    table_heat: { ...info('table_heat', 'Table heat and dead tables'), available: true, counts: { hot: 3, dormant: 2 }, bytes: { hot: 1, dormant: 2048 }, dead: [{ fqn: 'iceberg.raw.dead', storage_bytes: 2048, owner: 'mia' }] },
    view_usage: { ...info('view_usage', 'View dependency usage'), available: true, total_views: 356, views: [{ view: 'iceberg.mart.v', reads: 634, users: 38, base_tables: ['iceberg.raw.t'], base_count: 1 }], base_tables: [] },
    repeated_queries: { ...info('repeated_queries', 'Repeated queries: cache and MV candidates'), min_runs: 5, rows: [{ fingerprint: 'f', runs: 292, cpu_s: 323, avg_cpu_s: 1.1, saved_cpu_s: 322, n_users: 4, users: [], tools: [], tables: [], avg_scan_bytes: 10, sample_sql: 'SELECT  sum(x)\n FROM t', recommendation: 'result cache' }] },
    client_adoption: { ...info('client_adoption', 'Client and driver adoption'), tools: [{ tool: 'tableau', queries: 60, users: 5, share: 0.6 }], drivers: [{ driver: 'trino-jdbc', version: '468', queries: 8, users: 2 }], trend: [], trend_tools: [] },
    memory_pressure: { ...info('memory_pressure', 'Memory pressure and spill'), peak_mem_bytes: 1024, heap_bytes: 4096, spill_events: 0, spilled_bytes: 0, series: [], top: [] },
  },
};

const sim = (hour: string, extra: Record<string, number> = {}) => ({ t: hour, simulated: true, ...extra });
const capacityPlane = {
  tab: 'capacity',
  window: win,
  history: { hours: 3, seeded_hours: 2, live_hours: 1 },
  metrics: {
    cpu_utilisation: { ...info('cpu_utilisation', 'CPU utilisation'), mean_pct: 38.9, peak_pct: 98, hours_above_80: 30, seeded: true, seeded_hours: 2, live_hours: 1, note: 'includes seeded history', series: [sim('a', { cpu_avg_pct: 40, cpu_max_pct: 50 }), { t: 'b', cpu_avg_pct: 41, cpu_max_pct: 51, simulated: false }] },
    node_churn: { ...info('node_churn', 'Node churn'), joins: 9, leaves: 8, nodes_now: 3, series: [], events: [], seeded: true, seeded_hours: 2, live_hours: 1 },
    heap_headroom: { ...info('heap_headroom', 'Heap and query-memory headroom'), peak_heap_pct: 99.9, min_headroom_pct: 0.1, largest_query_peak_bytes: 2048, series: [] },
    autoscale_lag: { ...info('autoscale_lag', 'Autoscale lag'), episode_count: 2, mean_lag_hours: 2.5, queued_hours: 7, threshold: 1, series: [], seeded: true, seeded_hours: 2, live_hours: 1, episodes: [{ start: '2026-11-30T13:00:00Z', end: '2026-11-30T16:00:00Z', hours: 3, peak_queued: 17, nodes_at_start: 3, nodes_peak: 6, lag_hours: 2, scaled: true, simulated: true }] },
    rg_saturation: { ...info('rg_saturation', 'Resource-group saturation'), series: [], series_keys: ['adhoc'], groups: [{ rg: 'adhoc', hard_concurrency_limit: 10, max_queued_limit: 100, running_peak: 10, queued_peak: 6, peak_saturation: 1, saturated_hours: 4, queued_hours: 10 }] },
    concurrency_heatmap: { ...info('concurrency_heatmap', 'Concurrency heat map'), matrix: Array.from({ length: 7 }, (_, d) => Array.from({ length: 24 }, (_, h) => (d === 0 && h === 16 ? 13.5 : 1))), peak: { running: 13.5, weekday: 0, hour: 16 }, seeded: true, seeded_hours: 2, live_hours: 1 },
  },
};

const govPlane = {
  tab: 'governance',
  window: win,
  metrics: {
    access_denied: { ...info('access_denied', 'Access-denied rate'), totals: { queries: 100, denied_queries: 3, rate: 0.03, api_403: 4, api_401: 1, api_422: 2, api_denied: 7, denied_total: 10, denied_users: 4, combined_rate: 0.093 }, series: [], top_users: [{ user: 'dee', denied: 3 }], top_tables: [], top_endpoints: [{ endpoint: 'POST /api/v1/jobs', denied: 2 }], api_note: 'API 401/403 are counted from the access log' },
    grant_churn: { ...info('grant_churn', 'Grant and role churn'), current: { grants: 20, members: 18, mappings: 51 }, total_changes: 9, series: [], recent: [{ ts: '2026-12-10T10:00:00Z', kind: 'grant', action: 'add', subject: 'finance -> iceberg.finance_mart', detail: {}, simulated: true }], seeded: true },
    worksheet_usage: { ...info('worksheet_usage', 'Worksheet usage'), totals: { saved: 5, shared: 2, editor_runs: 40 }, series: [], by_team: [], by_user: [] },
    job_reliability: { ...info('job_reliability', 'Job and DAG reliability'), jobs: { series: [], totals: { runs: 200, succeeded: 183, success_rate: 0.915, retries: 2 } }, dags: { series: [], totals: { runs: 49, succeeded: 42, success_rate: 0.857, retries: 0 } }, recovery: { failures: 17, recovered: 7, mttr_s: 462 }, least_reliable: [] },
    platform_jobs: { ...info('platform_jobs', 'Discovery and retention volume'), internal_total: 40970, inventory: { objects: 29133, last_crawl: '2026-12-19T20:00:00Z' }, retention: { days: 30, events: 101529 }, series: [], by_source: [{ source: 'storage_growth', queries: 14076 }], iceberg_maintenance: [] },
  },
};

const crossPlane = {
  tab: 'cross',
  window: win,
  metrics: {
    cost_by_rg_hour: { ...info('cost_by_rg_hour', 'Cost per resource group by hour'), total_usd: 2.75, totals: [{ resource_group: 'prod', cost_usd: 2 }], groups: ['prod'], series: [{ t: 'x', prod: 2 }] },
    denied_retries: { ...info('denied_retries', 'Denied, then retried'), window_minutes: 30, denied: 3, retried: 2, retried_ok: 2, retry_rate: 0.67, median_retry_s: 300, users_denied: 2, users_retried: 1, users_retried_ok: 1, api_denied: 1, rows: [{ query_id: 'api-1', ts: '2026-12-18T11:00:00Z', user: 'eve', kind: 'api', tables: ['POST /api/v1/jobs (422)'], retried: false, retries: 0, retry_after_s: null, succeeded: null, success_after_s: null }, { query_id: 'a', ts: '2026-12-18T10:00:00Z', user: 'dee', tables: ['iceberg.s.secret'], retried: true, retries: 2, retry_after_s: 300, succeeded: true, success_after_s: 720 }] },
    queue_vs_load: { ...info('queue_vs_load', 'Queue time and failures against cluster load'), hours: 703, hours_with_cluster_load: 703, seeded: true, seeded_hours: 696, note: 'cluster load in seeded hours is simulated, not live', series: [sim('h1', { cpu_pct: 40, queue_p95_s: 0.1, failed: 2 })] },
  },
};

const status = { events: { hours: 100, first: null, last: null, queries: 59534, pending: 0 }, capacity: { hours: 720, seeded_hours: 714, live_hours: 6, first: null, last: null } };

const routes = () => ({
  '/api/v1/features': [{ id: 'platform_metrics', title: 'Platform metrics', status: 'ok' }],
  '/api/v1/platform_metrics/status': status,
  '/api/v1/platform_metrics/query-plane': queryPlane,
  '/api/v1/platform_metrics/capacity': capacityPlane,
  '/api/v1/platform_metrics/governance': govPlane,
  '/api/v1/platform_metrics/cross-plane': crossPlane,
});

function renderPage(url = '/') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => vi.unstubAllGlobals());

describe('platform_metrics model', () => {
  it('registers under Observability next to the overview', () => {
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/platform-metrics');
    expect(mod.parent).toBe('obs_dashboard');
  });
  it('splits seeded points onto a dashed key and joins the lines', () => {
    const data: Point[] = [{ t: '1', v: 1, simulated: true }, { t: '2', v: 2, simulated: true }, { t: '3', v: 3, simulated: false }];
    const out = splitSeeded(data, ['v']);
    expect(out[0].v).toBeNull();
    expect(out[0]['v' + SEED_SUFFIX]).toBe(1);
    expect(out[1].v).toBe(2); // last seeded point also starts the live line
    expect(out[1]['v' + SEED_SUFFIX]).toBe(2);
    expect(out[2].v).toBe(3);
    expect(out[2]['v' + SEED_SUFFIX]).toBeNull();
    expect(hasSeeded(data)).toBe(true);
    expect(hasSeeded([{ t: '1' }])).toBe(false);
  });
  it('formats seconds, sql and heat shades', () => {
    expect(fmtSecs(0.00052)).toBe('0.52ms');
    expect(fmtSecs(0.4)).toBe('400ms');
    expect(fmtSecs(null)).toBe('-');
    expect(shortSql('SELECT   a\n  FROM t', 12)).toBe('SELECT a FR…');
    expect(heatShade(0, 5)).toBe('transparent');
    expect(heatShade(5, 5)).toContain('100%');
  });
});

describe('platform_metrics page', () => {
  it('shows every query-plane metric with its definition and data source', async () => {
    mockFetch(routes());
    renderPage();
    for (const m of Object.values(queryPlane.metrics)) {
      expect(await screen.findByRole('region', { name: m.title })).toBeInTheDocument();
      expect(screen.getAllByText(m.definition).length).toBeGreaterThan(0);
      expect(screen.getByText(new RegExp(`Source: ${m.source}`))).toBeInTheDocument();
    }
    expect(screen.getByText('22.0%')).toBeInTheDocument(); // failure rate tile
    expect(screen.getByText('TABLE_NOT_FOUND')).toBeInTheDocument();
    expect(screen.getByText('result cache')).toBeInTheDocument();
    expect(screen.getByText('iceberg.raw.dead')).toBeInTheDocument();
  });

  it('reports a metric that failed without hiding the others', async () => {
    const broken = { ...queryPlane, metrics: { ...queryPlane.metrics, queue_wait: { ...info('queue_wait', 'Queue wait p50 / p95 / p99'), error: 'boom' } } };
    mockFetch({ ...routes(), '/api/v1/platform_metrics/query-plane': broken });
    renderPage();
    expect(await screen.findByText(/could not be computed: boom/)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Scan efficiency' })).toBeInTheDocument();
  });

  it('labels seeded capacity history: banner, badge, dashed charts and the heat map', async () => {
    mockFetch(routes());
    renderPage('/?tab=capacity');
    const cpu = await screen.findByRole('region', { name: 'CPU utilisation' });
    expect(within(cpu).getByText('seeded history')).toBeInTheDocument();
    expect(within(cpu).getByTestId('pm-chart')).toHaveAttribute('data-seeded', 'true');
    expect(screen.getByRole('status')).toHaveTextContent('714 hours of seeded history');
    const heat = screen.getByRole('grid', { name: /running queries by weekday/ });
    expect(within(heat).getAllByRole('gridcell')).toHaveLength(168);
    expect(screen.getByText(/Busiest slot: Mon 16:00 with 13.5 running/)).toBeInTheDocument();
    const lag = screen.getByRole('region', { name: 'Autoscale lag' });
    expect(within(lag).getByText('2 h')).toBeInTheDocument();
    expect(within(lag).getByText('seeded')).toBeInTheDocument();
    expect(screen.getByText('10 / 10')).toBeInTheDocument(); // resource group running vs limit
  });

  it('does not claim seeded history when there is none', async () => {
    const live = { ...capacityPlane, metrics: { ...capacityPlane.metrics, cpu_utilisation: { ...capacityPlane.metrics.cpu_utilisation, seeded: false, seeded_hours: 0, series: [{ t: 'a', cpu_avg_pct: 40, cpu_max_pct: 50, simulated: false }] } } };
    mockFetch({ ...routes(), '/api/v1/platform_metrics/capacity': live, '/api/v1/platform_metrics/status': { ...status, capacity: { ...status.capacity, seeded_hours: 0, live_hours: 720 } } });
    renderPage('/?tab=capacity');
    const cpu = await screen.findByRole('region', { name: 'CPU utilisation' });
    expect(within(cpu).queryByText('seeded history')).not.toBeInTheDocument();
    expect(within(cpu).getByTestId('pm-chart')).toHaveAttribute('data-seeded', 'false');
    expect(screen.queryByText(/hours of seeded history/)).not.toBeInTheDocument();
  });

  it('shows governance and cross-plane metrics', async () => {
    mockFetch(routes());
    renderPage('/?tab=governance');
    expect(await screen.findByRole('region', { name: 'Access-denied rate' })).toBeInTheDocument();
    const ad = screen.getByRole('region', { name: 'Access-denied rate' });
    expect(within(ad).getByText('Write-guard 422')).toBeInTheDocument();
    expect(within(ad).getByText('POST /api/v1/jobs')).toBeInTheDocument();
    expect(screen.getByText('finance -> iceberg.finance_mart')).toBeInTheDocument();
    expect(screen.getByText('7.7 min')).toBeInTheDocument(); // 462 s mean time to recover
    expect(screen.getByText('91.5%')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Cross-plane' }));
    const dr = await screen.findByRole('region', { name: 'Denied, then retried' });
    expect(within(dr).getByText('iceberg.s.secret')).toBeInTheDocument();
    expect(within(dr).getByText('succeeded')).toBeInTheDocument();
    expect(within(dr).getByText('POST /api/v1/jobs (422)')).toBeInTheDocument();
    expect(within(dr).getByText('Users denied, then retried')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Queue time and failures against cluster load' })).toBeInTheDocument();
  });

  it('asks the API for the chosen window and retry minutes', async () => {
    const fetchMock = mockFetch(routes());
    renderPage('/?tab=cross');
    await screen.findByRole('region', { name: 'Denied, then retried' });
    fireEvent.change(screen.getByLabelText('retry window'), { target: { value: '60' } });
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('retry_minutes=60'))).toBe(true));
    fireEvent.change(screen.getByLabelText('time window'), { target: { value: '30' } });
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('days=30'))).toBe(true));
  });

  it('is an empty state when the API feature did not load', async () => {
    mockFetch({ '/api/v1/features': [] });
    renderPage();
    expect(await screen.findByText('Platform metrics is not available')).toBeInTheDocument();
  });
});

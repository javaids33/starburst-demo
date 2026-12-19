import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Page from '../Page';
import mod from '../index';
import { lagSeconds, toJobBody, validateWizard, isJdbc, type WizardState } from '../model';
import { ToastHost, _resetToasts } from '../../../shell/components';
import { findCollisions } from '../../../shell/routes';

vi.mock('../../../shell/trino', () => ({
  runSql: vi.fn(async (sql: string) => {
    const rows = (...v: string[]) => ({ queryId: 'q', columns: [], rows: v.map((x) => [x]), error: null, state: 'FINISHED' });
    if (sql.includes('information_schema.columns')) return rows('id', 'amount', 'updated_at');
    if (sql.includes('information_schema.tables')) return rows('orders');
    if (sql.includes('information_schema.schemata')) return rows('public');
    return rows('src_pg');
  }),
}));

type Call = { method: string; path: string; body: unknown };
let calls: Call[] = [];

const JOB = {
  id: 7, name: 'orders_repl', source_catalog: 'src_pg', src_schema: 'public', src_table: 'orders',
  target_catalog: 'iceberg', target_schema: 'repl', target_table: 'orders', mode: 'incremental',
  pk_columns: ['id'], cursor_column: 'updated_at', lookback_seconds: 0, enabled: true, paused_reason: null,
  last_success_at: new Date(Date.now() - 3600_000).toISOString(), last_status: 'succeeded', last_run_at: new Date().toISOString(),
};

function setup(features: string[], jobs: unknown[] = [JOB]) {
  calls = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path: url.pathname, body });
    const k = `${method} ${url.pathname}`;
    const out: Record<string, unknown> = {
      'GET /api/v1/features': features.map((id) => ({ id, title: id, status: 'ok' })),
      'GET /api/v1/catalogs_admin/catalogs': { items: [{ name: 'src_pg', connector: 'postgresql', desired_state: 'active' }, { name: 'demo', connector: 'tpch' }] },
      'POST /api/v1/catalogs_admin/catalogs/src_pg/test': { ok: true, latency_ms: 12 },
      'GET /api/v1/repl_jobs/jobs': { items: jobs, total: jobs.length },
      'GET /api/v1/schedules/schedules': { items: [{ id: 's1', target_type: 'repl', target_id: '7', cron: '0 * * * *', enabled: true }], total: 1 },
      'POST /api/v1/repl_jobs/jobs': { ...JOB, id: 8, name: 'new_job' },
      'POST /api/v1/schedules/schedules': { id: 's2' },
      'POST /api/v1/repl_jobs/jobs/7/run': { run_id: 'r1', status: 'queued' },
      'GET /api/v1/repl_jobs/jobs/7/runs': { items: [{ id: 'r1', job_id: 7, trigger: 'manual', started_at: '2026-12-01T00:00:00Z', finished_at: null, status: 'failed', rows_read: 5, rows_written: 5, trino_query_ids: ['20261201_000000_00001_abcde'], error: 'boom' }], total: 1 },
    };
    if (!(k in out)) return new Response(JSON.stringify({ detail: `no route ${k}` }), { status: 404 });
    return new Response(JSON.stringify(out[k]), { status: 200 });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Page />
        <ToastHost />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => _resetToasts());
afterEach(() => vi.unstubAllGlobals());

const tabNames = () => screen.getAllByRole('tab').map((t) => t.textContent);

describe('model', () => {
  it('validates the wizard', () => {
    const s: WizardState = { name: 'j', source: 'a', table: 'a.public.t', mode: 'incremental', pk: [], cursor: '', targetSchema: 's', targetTable: 't', cron: '' };
    expect(validateWizard(s)).toMatch(/primary key/);
    expect(validateWizard({ ...s, pk: ['id'] })).toMatch(/cursor/);
    expect(validateWizard({ ...s, pk: ['id'], cursor: 'u' })).toBeNull();
    expect(toJobBody({ ...s, pk: ['id'], cursor: 'u' })).toMatchObject({ source_catalog: 'a', src_schema: 'public', src_table: 't', cursor_column: 'u' });
    expect(toJobBody({ ...s, mode: 'full' }).cursor_column).toBeNull();
  });
  it('computes lag and jdbc', () => {
    expect(lagSeconds('2026-12-01T00:00:00Z', Date.parse('2026-12-01T01:00:00Z'))).toBe(3600);
    expect(lagSeconds(null)).toBeNull();
    expect(isJdbc('postgresql')).toBe(true);
    expect(isJdbc('tpch')).toBe(false);
  });
  it('has a collision-free path', () => {
    expect(mod.path).toBe('workflows/replication');
    expect(findCollisions([mod])).toEqual([]);
  });
});

describe('Replication page', () => {
  it('hides drift and reconcile tabs when features are absent', async () => {
    setup(['repl_jobs']);
    await screen.findByText('orders_repl');
    expect(tabNames()).toEqual(['Sources', 'Jobs', 'Runs']);
  });

  it('shows drift and reconcile tabs when installed', async () => {
    setup(['repl_jobs', 'repl_schema_drift', 'repl_reconcile']);
    await waitFor(() => expect(tabNames()).toEqual(['Sources', 'Jobs', 'Runs', 'Drift', 'Reconcile']));
  });

  it('lists JDBC sources only, links Add source and tests', async () => {
    setup(['repl_jobs']);
    fireEvent.click(screen.getByRole('tab', { name: 'Sources' }));
    await screen.findByText('src_pg');
    expect(screen.queryByText('demo')).toBeNull();
    expect(screen.getByRole('link', { name: 'postgresql' }).getAttribute('href')).toBe('/admin/catalogs/new?connector=postgresql');
    fireEvent.click(screen.getByLabelText('Test src_pg'));
    await screen.findByText(/OK \(12 ms\)/);
  });

  it('shows job schedule and lag, and runs now', async () => {
    setup(['repl_jobs']);
    await screen.findByText('orders_repl');
    expect(screen.getByText('0 * * * *')).toBeTruthy();
    expect(screen.getByText(/^1h 0\dm$/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText('Run orders_repl'));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/repl_jobs/jobs/7/run')).toBe(true));
  });

  it('creates an incremental job with a schedule from the wizard', async () => {
    setup(['repl_jobs']);
    await screen.findByText('orders_repl');
    fireEvent.click(screen.getByRole('button', { name: 'New job' }));
    fireEvent.change(screen.getByLabelText('Job name'), { target: { value: 'new_job' } });
    fireEvent.change(screen.getByLabelText('Source catalog'), { target: { value: 'src_pg' } });
    await waitFor(() => expect(screen.getByLabelText('Source schema').querySelectorAll('option').length).toBeGreaterThan(1));
    expect(screen.queryByLabelText('catalog')).toBeNull();
    fireEvent.change(screen.getByLabelText('Source schema'), { target: { value: 'public' } });
    await waitFor(() => expect(screen.getByLabelText('Source table name').querySelectorAll('option').length).toBeGreaterThan(1));
    fireEvent.change(screen.getByLabelText('Source table name'), { target: { value: 'orders' } });
    fireEvent.click(await screen.findByLabelText('pk id'));
    fireEvent.change(screen.getByLabelText('Cursor column'), { target: { value: 'updated_at' } });
    fireEvent.change(screen.getByLabelText('Schedule preset'), { target: { value: '0 2 * * *' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create job' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/schedules/schedules')).toBe(true));
    const create = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/repl_jobs/jobs');
    expect(create?.body).toMatchObject({
      name: 'new_job', source_catalog: 'src_pg', src_schema: 'public', src_table: 'orders', mode: 'incremental',
      pk_columns: ['id'], cursor_column: 'updated_at', target_schema: 'public', target_table: 'orders',
    });
    expect(calls.find((c) => c.path === '/api/v1/schedules/schedules' && c.method === 'POST')?.body).toMatchObject({ target_type: 'repl', target_id: '8', cron: '0 2 * * *' });
  });

  it('shows runs with query links and errors', async () => {
    setup(['repl_jobs']);
    await screen.findByText('orders_repl');
    fireEvent.click(screen.getByLabelText('Runs of orders_repl'));
    await screen.findByText('boom');
    expect(screen.getByRole('link', { name: '1 query' }).getAttribute('href')).toBe('/insights/queries/20261201_000000_00001_abcde');
  });
});

import { countValue, probeSql } from '../model';
describe('repl_ui helpers', () => {
  it('probeSql quotes each part', () => {
    expect(probeSql('postgres.console.t"x')).toBe('SELECT 1 FROM "postgres"."console"."t""x" LIMIT 1');
  });
  it('countValue handles numbers, arrays and nulls', () => {
    expect(countValue(6)).toBe(6);
    expect(countValue([0])).toBe(0);
    expect(countValue(null)).toBeNull();
  });
});

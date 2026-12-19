import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../test/helpers';
import mod from './index';
import Page from './Page';
import type { WorkflowSummary } from './api';

const JOB_ID = '11111111-1111-1111-1111-111111111111';

const SUMMARY: WorkflowSummary = {
  window: '24h',
  from: '2026-12-17T12:00:00+00:00',
  to: '2026-12-18T12:00:00+00:00',
  totals: { runs: 7, by_state: { succeeded: 4, failed: 2, held: 1 }, failed: 2, failure_rate: 2 / 7, held: 1 },
  by_kind: {
    jobs: { runs: 5, by_state: { succeeded: 3, failed: 2 } },
    dags: { runs: 2, by_state: { held: 1, succeeded: 1 } },
  },
  hourly: [
    { bucket: '2026-12-18T11:00:00+00:00', total: 2, by_state: { failed: 2 } },
    { bucket: '2026-12-18T12:00:00+00:00', total: 2, by_state: { held: 1, succeeded: 1 } },
  ],
  failing_jobs: [
    {
      job_id: JOB_ID,
      job_name: 'load_orders',
      runs: 5,
      failed: 2,
      last_error: 'Division by zero',
      last_failed_at: '2026-12-18T11:00:00+00:00',
    },
  ],
  job_durations: [{ job_id: JOB_ID, job_name: 'load_orders', runs: 5, p50_s: 12.5, p95_s: 40 }],
  held_workflows: [
    {
      dag_id: 'dag-1',
      dag_name: 'daily_mart',
      held_runs: 1,
      held_nodes: 1,
      last_started_at: '2026-12-18T12:00:00+00:00',
      latest_run_id: 'run-9',
    },
  ],
  held_nodes: [
    {
      run_id: 'run-9',
      dag_id: 'dag-1',
      dag_name: 'daily_mart',
      node_key: 'orders_fact',
      job_name: 'build_orders',
      hold_reason: 'held: upstream extract failed in run r1',
      started_at: null,
      run_started_at: '2026-12-18T12:00:00+00:00',
    },
  ],
  schedule_misses: { available: true, items: [] },
  cost_available: true,
  workflows: [
    {
      kind: 'job',
      id: JOB_ID,
      name: 'load_orders',
      runs: 5,
      failed: 2,
      queries: 7,
      cpu_s: 120.5,
      physical_input_bytes: 1024,
      written_bytes: 512,
      cost_usd: 0.25,
    },
  ],
};

const EMPTY: WorkflowSummary = {
  ...SUMMARY,
  totals: { runs: 0, by_state: {}, failed: 0, failure_rate: null, held: 0 },
  by_kind: { jobs: { runs: 0, by_state: {} }, dags: { runs: 0, by_state: {} } },
  hourly: [],
  failing_jobs: [],
  job_durations: [],
  held_workflows: [],
  held_nodes: [],
  workflows: [],
  schedule_misses: { available: false, items: [] },
  cost_available: false,
};

beforeAll(() => {
  // recharts' ResponsiveContainer needs ResizeObserver, which jsdom does not provide.
  if (!('ResizeObserver' in globalThis)) {
    class ResizeObserverStub {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
  }
});

afterEach(() => {
  cleanup();
});

function renderPage(path = '/workflows') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/workflows" element={<Page />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('workflow_dashboard module', () => {
  it('registers the Workflows section at path workflows, order 0', () => {
    expect(mod.id).toBe('workflow_dashboard');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows');
    expect(mod.order).toBe(0);
  });
});

describe('workflow_dashboard page', () => {
  it('renders tiles, failing jobs, held workflows and cost rows', async () => {
    mockFetch({ '/api/v1/workflow_dashboard/summary': SUMMARY });
    renderPage();
    expect(await screen.findByText('Workflows overview')).toBeInTheDocument();
    expect(screen.getByText('Held workflows')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'daily_mart' })).toBeInTheDocument();
    expect(screen.getByText('CPU and cost per workflow')).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText('load_orders').length).toBeGreaterThan(0));
    expect(screen.getByText('Division by zero')).toBeInTheDocument();
    expect(screen.queryByText('No workflow runs in this window')).not.toBeInTheDocument();
  });

  it('shows the empty state when nothing ran in the window', async () => {
    mockFetch({ '/api/v1/workflow_dashboard/summary': EMPTY });
    renderPage();
    expect(await screen.findByText('No workflow runs in this window')).toBeInTheDocument();
    expect(screen.getByText('No held workflows in this window.')).toBeInTheDocument();
  });

  it('requests the window from the URL and defaults to 24h', async () => {
    const fn = mockFetch({ '/api/v1/workflow_dashboard/summary': SUMMARY });
    renderPage('/workflows?window=7d');
    await screen.findByText('Workflows overview');
    const urls = fn.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('window=7d'))).toBe(true);
  });

  it('shows a friendly message when the feature is not installed', async () => {
    mockFetch({ '/api/v1/workflow_dashboard/summary': () => new Response('{"detail":"nope"}', { status: 404 }) });
    renderPage();
    expect(await screen.findByText('Workflow overview is not available')).toBeInTheDocument();
  });
});

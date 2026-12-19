import { describe, expect, it, vi, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Page from '../Page';
import mod from '../index';

vi.mock('@monaco-editor/react', () => ({
  default: (p: { value?: string }) => <pre data-testid="monaco">{p.value}</pre>,
  DiffEditor: () => null,
}));

const base = {
  query_id: 'q1', state: 'FINISHED', user_name: 'alice', source: 'dbt', env: 'dev', client_tags: ['a'], sql: 'insert into t select 1',
  queued_s: 0.1, analysis_s: 0.2, planning_s: 0.3, execution_s: 1, wall_s: 1.6, cpu_s: 2, query_type: 'INSERT',
  io_inputs: [{ fqn: 'iceberg.s.src', snapshotId: 12345, columns: ['a'], physicalInputRows: 10, physicalInputBytes: 100 }],
  output_table: 'iceberg.s.t', output_table_source: 'io',
  column_lineage: { output: 'iceberg.s.t', columns: [{ column: 'a', sources: [{ table: 'iceberg.s.src', column: 'a' }] }] },
  plans: {
    plan: 'Fragment 0',
    json_plan: { '0': { id: '8', name: 'Output', children: [{ id: '6', name: 'TableScan', children: [] }] } },
    operator_summaries: [{ stageId: 0, operatorId: 0, planNodeId: '6', operatorType: 'TableScanOperator', addInputWall: '5ms', inputPositions: 10, outputPositions: 10 }],
  },
};

function mockApi(row: unknown) {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const u = String(input);
    const ok = (b: unknown) => new Response(JSON.stringify(b), { status: 200 });
    if (u.includes('/query_events/')) return ok(row);
    if (u.includes('/settings/public')) return ok({ env: 'dev', public_trino_url: 'http://t:8080', auth_mode: 'header' });
    if (u.includes('/features')) return ok([{ id: 'query_history', title: 'h', status: 'ok' }]);
    if (u.includes('/similar/')) return ok([{ query_id: 'q0', end_time: '2026-01-01T00:00:00Z', wall_s: 1, state: 'FINISHED' }]);
    return new Response('{}', { status: 404 });
  }));
}

function renderPage(at = '/insights/queries/q1') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="insights/queries/:id" element={<Page />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('query_detail', () => {
  it('module is hidden and nested under query_history', () => {
    expect(mod.parent).toBe('query_history');
    expect(mod.hidden).toBe(true);
    expect(mod.path).toBe('insights/queries/:id');
  });

  it('INSERT..SELECT shows lineage and tables; no Failure tab', async () => {
    mockApi(base);
    renderPage();
    await screen.findByText('Overview');
    expect(screen.queryByRole('tab', { name: 'Failure' })).toBeNull();
    expect(await screen.findByRole('link', { name: 'Open in Trino UI' })).toHaveAttribute('href', 'http://t:8080/ui/query.html?q1');
    await userEvent.click(screen.getByRole('tab', { name: 'Lineage' }));
    expect(await screen.findAllByTestId('lineage-row')).toHaveLength(1);
    await userEvent.click(screen.getByRole('tab', { name: 'Tables' }));
    expect(await screen.findByText('iceberg.s.t')).toBeInTheDocument();
  });

  it('renders operator table and plan tree from fixture', async () => {
    mockApi(base);
    renderPage();
    await userEvent.click(await screen.findByRole('tab', { name: 'Stages & operators' }));
    expect(await screen.findAllByTestId('plan-row')).toHaveLength(2);
    expect(screen.getByText('TableScanOperator', { selector: 'td' })).toBeInTheDocument();
  });

  it('failed query shows Failure tab', async () => {
    mockApi({ ...base, state: 'FAILED', error_code: 'DIVISION_BY_ZERO', error_type: 'USER_ERROR', failure_message: 'Division by zero' });
    renderPage();
    await userEvent.click(await screen.findByRole('tab', { name: 'Failure' }));
    expect(await screen.findByText('Division by zero')).toBeInTheDocument();
  });

  it('missing plans show EmptyState, not an error', async () => {
    mockApi({ ...base, plans: null });
    renderPage();
    await userEvent.click(await screen.findByRole('tab', { name: 'Plan' }));
    expect(screen.getByText('No plan stored')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Stages & operators' }));
    expect(screen.getByText('No stage or operator data')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('similar runs tab lists earlier runs', async () => {
    mockApi(base);
    renderPage();
    await userEvent.click(await screen.findByRole('tab', { name: 'Similar runs' }));
    await waitFor(() => expect(screen.getByRole('link', { name: 'q0' })).toBeInTheDocument());
  });
});

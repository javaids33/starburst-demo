import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import ImportAirflowPage from './ImportAirflowPage';
import mod from './index';
import type { Preview } from './api';

const preview: Preview = {
  files: ['etl.py'],
  warnings: [],
  summary: { dags: 1, jobs: 2, edges: 1, stubs: 1, warnings: 1 },
  dags: [
    {
      dag_id: 'etl', name: 'etl', file: 'etl.py', cron: '0 3 * * *', schedule_source: '0 3 * * *', warnings: [],
      jobs: [
        { task_id: 'a', name: 'etl__a', operator: 'TrinoOperator', statements: [{ kind: 'sql', sql: 'SELECT 1' }], params: {}, stub: false, warnings: [] },
        { task_id: 'b', name: 'etl__b', operator: 'PythonOperator', statements: [{ kind: 'sql', sql: 'SELECT 1' }], params: {}, stub: true, warnings: ['PythonOperator cannot be converted'] },
      ],
      edges: [{ from: 'a', to: 'b' }],
    },
  ],
};

const calls: { path: string; body: unknown }[] = [];
let status = 200;

beforeEach(() => {
  calls.length = 0;
  status = 200;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const u = new URL(String(input), 'http://localhost');
      calls.push({ path: u.pathname, body: init?.body });
      if (status !== 200) return new Response(JSON.stringify({ detail: 'nope' }), { status });
      if (u.pathname.endsWith('/preview')) return new Response(JSON.stringify(preview), { status: 200 });
      if (u.pathname.endsWith('/apply'))
        return new Response(JSON.stringify({ batch_id: 'b1', dags: [{ name: 'etl' }], jobs: 2, schedules: 1, warnings: [] }), { status: 201 });
      return new Response('{}', { status: 404 });
    }),
  );
});

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ImportAirflowPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('import_airflow', () => {
  it('registers under Workflows', () => {
    expect(mod.id).toBe('import_airflow');
    expect(mod.section).toBe('Workflows');
    expect(mod.path).toBe('workflows/import/airflow');
    expect(mod.parent).toBe('workflow_ui');
  });

  it('uploads, previews and applies', async () => {
    renderPage();
    const input = screen.getByLabelText('DAG files') as HTMLInputElement;
    const file = new File(['x'], 'etl.py', { type: 'text/x-python' });
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(screen.getByText('Preview import'));
    await screen.findByLabelText('DAG etl');
    expect(screen.getByText('PythonOperator cannot be converted')).toBeTruthy();
    expect(screen.getByText('a \u2192 b')).toBeTruthy();
    expect(calls[0].body).toBeInstanceOf(FormData);
    fireEvent.click(screen.getByText('Create 1 DAG'));
    await screen.findByText(/Created 2 jobs, 1 DAGs and 1 schedules/);
  });

  it('shows the not-installed state on 404', async () => {
    status = 404;
    renderPage();
    fireEvent.change(screen.getByLabelText('DAG files'), { target: { files: [new File(['x'], 'a.py')] } });
    fireEvent.click(screen.getByText('Preview import'));
    await waitFor(() => expect(screen.getByText('Airflow import is not installed')).toBeTruthy());
  });
});

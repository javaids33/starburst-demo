import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import ImportSqlPage from './ImportSqlPage';
import mod from './index';
import { findCollisions } from '../../shell/routes';

vi.mock('../../shell/components/DagView', () => ({
  DagView: ({ nodes, edges }: { nodes: { id: string; label: string }[]; edges: { source: string; target: string }[] }) => (
    <div data-testid="dag">
      {nodes.map((n) => n.label).join(',')}|{edges.map((e) => `${e.source}->${e.target}`).join(',')}
    </div>
  ),
}));

const calls: { method: string; path: string; body: unknown }[] = [];
const preview = {
  batch_id: 'b1',
  source_name: null,
  jobs: [
    { name: 'a', path: 'a.sql', statements: [{ kind: 'sql', sql: 'x' }], reads: [], writes: ['c.s.x'] },
    { name: 'b', path: 'b.sql', statements: [{ kind: 'sql', sql: 'y' }], reads: ['c.s.x'], writes: [] },
  ],
  edges: [{ from: 'a', to: 'b', source: 'inferred', via: ['c.s.x'] }],
  warnings: ['dropped inferred edge b -> a: it would create a cycle'],
};

beforeEach(() => {
  calls.length = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), 'http://localhost').pathname;
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method: init?.method ?? 'GET', path, body });
      const ok = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });
      if (path.endsWith('/import_sql/preview')) return ok(preview);
      if (path.endsWith('/import_sql/apply'))
        return ok({ batch_id: 'b1', jobs: [{ name: 'load_x', job_id: 'j1', path: 'a.sql' }, { name: 'b', job_id: 'j2', path: 'b.sql' }], dag: { id: 'd1', name: 'import_x' }, edges: [] });
      return new Response('{}', { status: 404 });
    }),
  );
});

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ImportSqlPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('import_sql', () => {
  it('has a collision-free route', () => {
    expect(mod.path).toBe('workflows/import/sql');
    expect(findCollisions([mod])).toEqual([]);
  });

  it('uploads, previews, renames and applies', async () => {
    wrap();
    const file = new File(['create table x as select 1'], 'a.sql', { type: 'text/plain' });
    fireEvent.change(screen.getByLabelText('SQL files'), { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await screen.findByTestId('dag');
    expect(screen.getByTestId('dag').textContent).toBe('a,b|a->b');
    expect(screen.getByText(/would create a cycle/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Name for a.sql'), { target: { value: 'load_x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create 2 jobs' }));
    await screen.findByText(/Created 2 jobs and DAG import_x/);
    const apply = calls.find((c) => c.path.endsWith('/apply'))!;
    expect(apply.body).toEqual({ batch_id: 'b1', renames: { a: 'load_x' } });
    await waitFor(() => expect(screen.getByRole('link', { name: 'load_x' })).toBeTruthy());
  });
});

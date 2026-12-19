import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Page from '../Page';
import mod from '../index';
import { findCollisions } from '../../../shell/routes';
import { registerFeaturePanel, registerTableTab, resetExtensions } from '../../../shell/extensions';
import { _resetToasts } from '../../../shell/components';

vi.mock('@monaco-editor/react', () => ({
  default: ({ value }: { value?: string }) => <pre data-testid="monaco">{value}</pre>,
  DiffEditor: () => <div />,
}));

type Call = { method: string; url: string; body: unknown };
let calls: Call[] = [];

const detail = {
  type: 'BASE TABLE',
  connector: 'iceberg',
  comment: 'hello',
  is_iceberg: true,
  ddl: 'CREATE TABLE iceberg.demo.t (id integer)',
  columns: [{ name: 'id', type: 'integer', nullable: true, comment: null }],
};

function stubFetch(over: (c: Call) => Response | undefined = () => undefined) {
  calls = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const call: Call = { method: init?.method ?? 'GET', url, body: init?.body ? JSON.parse(String(init.body)) : undefined };
      calls.push(call);
      const o = over(call);
      if (o) return o;
      const j = (v: unknown) => new Response(JSON.stringify(v), { status: 200 });
      if (url.startsWith('/api/v1/catalog_explorer/tree')) {
        if (url.includes('schema=')) return j({ tables: [{ name: 't', type: 'BASE TABLE' }] });
        if (url.includes('catalog=')) return j({ schemas: ['demo', 'information_schema'] });
        return j({ catalogs: [{ name: 'iceberg', connector: 'iceberg' }, { name: 'tpch', connector: 'tpch' }] });
      }
      if (url.endsWith('/comment')) return j({ ok: true });
      if (url.startsWith('/api/v1/catalog_explorer/table/')) return j(detail);
      if (url.startsWith('/api/v1/catalog_explorer/maintenance'))
        return j({ sql: 'ALTER TABLE x EXECUTE optimize', columns: ['metric'], rows: [[42]], error: null });
      if (url === '/api/v1/query')
        return j({ query_id: 'q1', state: 'FINISHED', columns: [{ name: 'id', type: 'integer' }], rows: [[1], [2]], error: null });
      return new Response('{}', { status: 404 });
    }),
  );
}

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/catalogs/*" element={<Page />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  resetExtensions();
  _resetToasts();
});

describe('catalog explorer', () => {
  it('uses catalogs/* without colliding with data tools', () => {
    expect(mod.path).toBe('catalogs/*');
    expect(findCollisions([mod, { id: 'x', path: 'data/iceberg' }, { id: 'y', path: 'data/:catalog/foo' }])).toEqual([]);
  });

  it('lists schemas of a catalog', async () => {
    stubFetch();
    renderAt('/catalogs/iceberg');
    expect(await screen.findAllByText('demo')).not.toHaveLength(0);
    expect(screen.getByRole('heading', { name: 'iceberg' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create schema' })).toBeInTheDocument();
  });

  it('opens a table, shows sample rows and tabs', async () => {
    stubFetch();
    registerTableTab({ id: 'extra', label: 'Extra tab', order: 5, Component: () => <div>extra body</div> });
    registerFeaturePanel('table.sidebar', { id: 'p', Component: () => <div>sidebar panel</div> });
    renderAt('/catalogs/iceberg/demo/t');
    expect(await screen.findByRole('heading', { name: 't' })).toBeInTheDocument();
    expect(await screen.findByText('Extra tab')).toBeInTheDocument();
    expect(screen.getByText('extra body')).toBeInTheDocument();
    expect(screen.getByText('sidebar panel')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Sample' }));
    await waitFor(() => expect(screen.getAllByText('2 rows').length).toBeGreaterThan(0));
    const q = calls.find((c) => c.url === '/api/v1/query');
    expect(String(JSON.stringify(q?.body))).toContain('LIMIT 100');
    expect((q?.body as { max_rows: number }).max_rows).toBe(100);
  });

  it('shows when a managed MV was last refreshed', async () => {
    stubFetch((c) =>
      c.url.startsWith('/api/v1/catalog_explorer/table/')
        ? new Response(JSON.stringify({ ...detail, last_refreshed: new Date(Date.now() - 5 * 60_000).toISOString() }), { status: 200 })
        : undefined,
    );
    renderAt('/catalogs/iceberg/demo/t');
    expect(await screen.findByText('Last refreshed')).toBeInTheDocument();
  });

  it('edits the table comment', async () => {
    stubFetch();
    renderAt('/catalogs/iceberg/demo/t');
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Table comment' }));
    const input = screen.getByLabelText('Table comment');
    await userEvent.clear(input);
    await userEvent.type(input, 'new');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.url.endsWith('/table/iceberg/demo/t/comment'))).toBe(true));
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ comment: 'new' });
  });

  it('runs maintenance after confirmation and shows counts', async () => {
    stubFetch();
    renderAt('/catalogs/iceberg/demo/t?tab=maintenance');
    await userEvent.click(await screen.findByRole('button', { name: 'Optimize' }));
    await userEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(await screen.findByText('42')).toBeInTheDocument();
  });

  it('hides admin actions after a 403', async () => {
    stubFetch((c) => (c.method === 'DELETE' ? new Response(JSON.stringify({ detail: 'admin required' }), { status: 403 }) : undefined));
    renderAt('/catalogs/iceberg/demo/t');
    await userEvent.click(await screen.findByRole('button', { name: 'Drop' }));
    await userEvent.type(screen.getByLabelText('Confirmation name'), 't');
    await userEvent.click(screen.getAllByRole('button', { name: 'Drop' }).at(-1)!);
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Rename' })).not.toBeInTheDocument());
  });
});

import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import { ToastHost, _resetToasts } from '../../../shell/components';
import Page from '../Page';
import { buildScope, toRows } from '../model';
import mod from '../index';

const commits = [
  { sha: 'b'.repeat(40), short: 'bbbbbbbb', author: 'admin', time: 1700000100, message: 'add region', parents: ['a'.repeat(40)], stats: { added: 1, removed: 0, changed: 2, files: 9 } },
  { sha: 'a'.repeat(40), short: 'aaaaaaaa', author: 'admin', time: 1700000000, message: 'baseline', parents: [], stats: { added: 9, removed: 0, changed: 0, files: 9 } },
];
const diff = {
  from: 'a'.repeat(40),
  to: 'live',
  summary: { added: 0, removed: 0, changed: 1, total: 1 },
  covered: ['iceberg'],
  items: [
    {
      path: 'iceberg/s/t.table.json',
      name: 'iceberg.s.t',
      kind: 'table',
      change: 'changed',
      fields: ['columns'],
      additions: 1,
      deletions: 0,
      diff: '--- a/x\n+++ b/x\n@@ -1,2 +1,3 @@\n {\n-  "a": 1\n+  "a": 2,\n+  "b": 3\n }\n',
    },
  ],
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ToastHost />
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function routes(drifted: boolean, post?: (init?: RequestInit) => unknown) {
  return {
    '/api/v1/catalog_as_code/history': { items: commits, total: 2, repo: '/data/catalog-git' },
    '/api/v1/catalog_as_code/drift': drifted
      ? { has_baseline: true, drifted: true, head: 'a'.repeat(40), summary: { added: 0, removed: 0, changed: 1, total: 1 }, items: diff.items }
      : { has_baseline: true, drifted: false, head: 'a'.repeat(40), summary: { added: 0, removed: 0, changed: 0, total: 0 }, items: [] },
    '/api/v1/catalog_as_code/diff': diff,
    '/api/v1/catalog_as_code/export': post ?? { sha: 'c'.repeat(40), short: 'cccccccc', committed: true, stats: { added: 0, removed: 0, changed: 1, files: 9 }, covered: ['iceberg'] },
    '/api/v1/bundle_export/catalogs/iceberg/schemas': { items: [{ name: 's' }, { name: 'other' }] },
    '/api/v1/bundle_export/catalogs': { items: [{ name: 'iceberg' }] },
  };
}

afterEach(() => _resetToasts());

describe('catalog_as_code', () => {
  it('registers under Admin at admin/catalog-code', () => {
    expect(mod.id).toBe('catalog_as_code');
    expect(mod.section).toBe('Admin');
    expect(mod.path).toBe('admin/catalog-code');
  });

  it('buildScope: whole catalog or qualified schemas', () => {
    expect(buildScope('iceberg', true, new Set(['x']))).toEqual({ catalogs: ['iceberg'], schemas: [] });
    expect(buildScope('iceberg', false, new Set(['b', 'a']))).toEqual({ catalogs: [], schemas: ['iceberg.a', 'iceberg.b'] });
  });

  it('toRows pairs removed and added lines for the side-by-side view', () => {
    const rows = toRows(diff.items[0].diff as string);
    expect(rows.map((r) => r.kind)).toEqual(['hunk', 'ctx', 'chg', 'add', 'ctx']);
    expect(rows[2]).toMatchObject({ left: '  "a": 1', right: '  "a": 2,' });
  });

  it('shows the drift banner, the history and a live diff by default', async () => {
    mockFetch(routes(true));
    renderPage();
    expect(await screen.findByRole('alert')).toHaveTextContent(/Drift/);
    expect(await screen.findByText('add region')).toBeInTheDocument();
    expect(await screen.findByLabelText('Unified diff')).toHaveTextContent('"a": 2,');
    fireEvent.click(screen.getByRole('button', { name: 'Side by side' }));
    expect(screen.getByLabelText('Side-by-side diff')).toBeInTheDocument();
  });

  it('shows a clean banner when live equals the last commit', async () => {
    mockFetch(routes(false));
    renderPage();
    expect(await screen.findByRole('status')).toHaveTextContent(/matches the last commit/);
  });

  it('exports with the chosen scope and message', async () => {
    const fn = mockFetch(routes(false));
    renderPage();
    await screen.findByText('baseline');
    fireEvent.click(screen.getByLabelText('Selected schemas'));
    fireEvent.click(await screen.findByLabelText('schema s'));
    fireEvent.change(screen.getByLabelText('Commit message'), { target: { value: 'my change' } });
    fireEvent.click(screen.getByRole('button', { name: 'Export and commit' }));
    await waitFor(() => {
      const call = fn.mock.calls.find(([u, i]) => String(u).endsWith('/catalog_as_code/export') && (i as RequestInit)?.method === 'POST');
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toEqual({
        scope: { catalogs: [], schemas: ['iceberg.s'] },
        message: 'my change',
      });
    });
    expect(await screen.findByText(/Committed cccccccc/)).toBeInTheDocument();
  });
});

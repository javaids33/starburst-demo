import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const post = vi.fn();
vi.mock('../../../shell/api', () => ({
  api: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a), put: vi.fn(), del: vi.fn() },
}));
vi.mock('../../../shell/components', async (orig) => {
  const real = await orig<typeof import('../../../shell/components')>();
  return {
    ...real,
    MonacoSql: ({ value }: { value: string }) => <pre data-testid="editor">{value}</pre>,
    SqlDiff: () => <div data-testid="diff" />,
    DataTable: ({ rows, onRowClick }: { rows: { id: number; fqname: string }[]; onRowClick?: (r: never) => void }) => (
      <ul>
        {rows.map((r) => (
          <li key={r.id}>
            <button type="button" onClick={() => onRowClick?.(r as never)}>
              {r.fqname}
            </button>
          </li>
        ))}
      </ul>
    ),
  };
});

import Page from '../Page';

const asset = {
  id: 1, kind: 'view', fqname: 'iceberg.demo.v_t', sql: 'SELECT 1', current_version: 2, deployed_version: 1,
  deployed: true, stale: true, owner: 'a', description: null, created_at: '2026-01-01T00:00:00Z',
};

describe('business_logic Page', () => {
  it('lists assets, opens one, validates and shows dependencies', async () => {
    get.mockImplementation(async (path: string) => {
      if (path.endsWith('/dependencies')) return { reads: ['iceberg.demo.t'], writes: null };
      if (path.endsWith('/assets/1')) return { ...asset, versions: [{ asset_id: 1, version: 1, sql: 'SELECT 0', author: 'a', ts: '', note: null }] };
      return { items: [asset], total: 1 };
    });
    post.mockResolvedValue({ ok: false, diagnostics: [{ idx: 0, severity: 'error', message: 'boom', line: 2, col: 1 }] });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Page />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByText('iceberg.demo.v_t'));
    await waitFor(() => expect(screen.getByText('iceberg.demo.t')).toBeInTheDocument());
    expect(screen.getByText(/stale/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Validate' }));
    await waitFor(() => expect(screen.getByText(/boom/)).toBeInTheDocument());
    expect(post).toHaveBeenCalledWith('/business_logic/assets/1/validate');
  });
});

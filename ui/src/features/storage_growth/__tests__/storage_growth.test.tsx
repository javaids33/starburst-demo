import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { getTableTabs } from '../../../shell/extensions';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import Page from '../Page';
import TableStorageTab from '../TableStorageTab';
import { chartRows, isSmallFileHeavy, scopeComplete, seriesParams, windowSummary } from '../model';
import type { SeriesPoint } from '../types';

// recharts' ResponsiveContainer needs ResizeObserver, which jsdom does not provide.
if (!('ResizeObserver' in globalThis)) {
  (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const point = (at: string, total: number, small = 0, files = 10): SeriesPoint => ({
  sampled_at: at,
  total_bytes: total,
  file_count: files,
  record_count: 100,
  snapshot_count: 3,
  small_file_count: small,
  tables: 1,
});

const topItem = {
  catalog: 'iceberg',
  schema: 'marts',
  table: 'orders',
  fqn: 'iceberg.marts.orders',
  sampled_at: '2026-12-18T12:00:00Z',
  total_bytes: 2_000_000,
  file_count: 40,
  record_count: 1000,
  snapshot_count: 5,
  small_file_count: 30,
  small_file_ratio: 0.75,
  location: 's3://wh/marts/orders',
  growth_7d_bytes: 500_000,
};

function renderWithClient(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('storage_growth model', () => {
  it('builds /series params that stop at the chosen level', () => {
    const scope = { catalog: 'iceberg', schema: 's', table: 't' };
    expect(seriesParams('catalog', scope, 30)).toEqual({ level: 'catalog', catalog: 'iceberg', days: 30 });
    expect(seriesParams('schema', scope, 7)).toEqual({ level: 'schema', catalog: 'iceberg', schema: 's', days: 7 });
    expect(seriesParams('table', scope, 90)).toEqual({ level: 'table', catalog: 'iceberg', schema: 's', table: 't', days: 90 });
  });

  it('requires the parts each level needs', () => {
    expect(scopeComplete('catalog', { catalog: 'c', schema: '', table: '' })).toBe(true);
    expect(scopeComplete('schema', { catalog: 'c', schema: '', table: '' })).toBe(false);
    expect(scopeComplete('table', { catalog: 'c', schema: 's', table: '' })).toBe(false);
    expect(scopeComplete('table', { catalog: 'c', schema: 's', table: 't' })).toBe(true);
  });

  it('growth is null with fewer than two samples', () => {
    expect(windowSummary([point('2026-12-18T00:00:00Z', 10)]).delta).toBeNull();
    expect(windowSummary([point('2026-12-18T00:00:00Z', 10), point('2026-12-18T01:00:00Z', 25)])).toEqual({
      current: 25,
      delta: 15,
    });
  });

  it('flags tables dominated by small files only when there are enough files', () => {
    expect(isSmallFileHeavy({ file_count: 40, small_file_ratio: 0.75 })).toBe(true);
    expect(isSmallFileHeavy({ file_count: 4, small_file_ratio: 1 })).toBe(false);
    expect(isSmallFileHeavy({ file_count: 40, small_file_ratio: null })).toBe(false);
  });

  it('chart rows keep the sample time as a short label', () => {
    expect(chartRows([point('2026-12-18T12:00:00Z', 5)])[0].t).toBe('2026-12-18 12:00');
  });
});

describe('storage_growth feature module', () => {
  it('registers the page at observability/storage and an iceberg-only Storage tab', () => {
    expect(mod.id).toBe('storage_growth');
    expect(mod.section).toBe('Observability');
    expect(mod.path).toBe('observability/storage');
    const iceberg = getTableTabs({ catalog: 'c', schema: 's', table: 't', connector: 'iceberg' });
    expect(iceberg.map((t) => t.id)).toContain('storage_growth');
    const pg = getTableTabs({ catalog: 'c', schema: 's', table: 't', connector: 'postgresql' });
    expect(pg.map((t) => t.id)).not.toContain('storage_growth');
  });
});

describe('storage_growth page', () => {
  it('lists the top tables and loads a catalog series', async () => {
    mockFetch({
      '/api/v1/features': [{ id: 'storage_growth', title: 'Storage growth', status: 'ok' }],
      '/api/v1/storage_growth/top': { items: [topItem], total: 1, by: 'bytes', limit: 50 },
      '/api/v1/storage_growth/series': {
        level: 'catalog',
        catalog: 'iceberg',
        schema: null,
        table: null,
        days: 30,
        points: [point('2026-12-18T00:00:00Z', 1_000_000), point('2026-12-18T12:00:00Z', 2_000_000)],
      },
    });
    renderWithClient(<Page />);
    expect(await screen.findByText('iceberg.marts.orders')).toBeInTheDocument();
    expect(screen.getByText('many small files')).toBeInTheDocument();
    const input = screen.getByLabelText('Catalog');
    fireEvent.change(input, { target: { value: 'iceberg' } });
    await waitFor(() => expect(screen.getByText('Change, last 30 days')).toBeInTheDocument());
    expect(screen.getAllByText(/^\+\d/).length).toBeGreaterThan(0);
  });

  it('posts a sample run when Sample now is clicked', async () => {
    const f = mockFetch({
      '/api/v1/features': [{ id: 'storage_growth', title: 'Storage growth', status: 'ok' }],
      '/api/v1/storage_growth/top': { items: [], total: 0, by: 'bytes', limit: 50 },
      '/api/v1/storage_growth/sample': { stored: 2, sampled: 2, failed: [] },
    });
    renderWithClient(<Page />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sample now' }));
    await waitFor(() => {
      const posted = f.mock.calls.some(([u, init]) => String(u).endsWith('/storage_growth/sample') && init?.method === 'POST');
      expect(posted).toBe(true);
    });
  });

  it('shows the not-installed state when the feature is missing', async () => {
    mockFetch({ '/api/v1/features': [] });
    renderWithClient(<Page />);
    expect(await screen.findByText('Storage growth is not installed')).toBeInTheDocument();
  });
});

describe('storage_growth table tab', () => {
  it('shows size and change for the table', async () => {
    mockFetch({
      '/api/v1/features': [{ id: 'storage_growth', title: 'Storage growth', status: 'ok' }],
      '/api/v1/storage_growth/series': {
        level: 'table',
        catalog: 'iceberg',
        schema: 'marts',
        table: 'orders',
        days: 30,
        points: [point('2026-12-18T00:00:00Z', 1024), point('2026-12-18T12:00:00Z', 3072)],
      },
    });
    renderWithClient(
      <TableStorageTab table={{ catalog: 'iceberg', schema: 'marts', table: 'orders', connector: 'iceberg' }} />,
    );
    expect(await screen.findByText('Size')).toBeInTheDocument();
    expect(screen.getByText('+2.0 KB')).toBeInTheDocument();
  });
});

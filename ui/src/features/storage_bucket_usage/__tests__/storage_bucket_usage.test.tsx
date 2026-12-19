import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { mockFetch } from '../../../test/helpers';
import mod from '../index';
import Page from '../Page';
import { chartRows, seriesParams, signedBytes, windowSummary } from '../model';
import type { SeriesPoint } from '../types';

if (!('ResizeObserver' in globalThis)) {
  (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const point = (at: string, total: number): SeriesPoint => ({
  sampled_at: at,
  object_count: 10,
  total_bytes: total,
  truncated: false,
  prefixes: 2,
});

const FEATURES = [{ id: 'storage_bucket_usage', title: 'Storage buckets', status: 'ok' }];

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('storage_bucket_usage model', () => {
  it('omits empty prefix from series params', () => {
    expect(seriesParams('warehouse', ' ', 30)).toEqual({ bucket: 'warehouse', days: 30 });
    expect(seriesParams('warehouse', 'demo/', 7)).toEqual({ bucket: 'warehouse', days: 7, prefix: 'demo/' });
  });
  it('summarises the window and formats signed deltas', () => {
    expect(windowSummary([point('2026-12-18T00:00:00Z', 5)]).delta).toBeNull();
    expect(windowSummary([point('2026-12-17T00:00:00Z', 5), point('2026-12-18T00:00:00Z', 9)])).toEqual({ current: 9, delta: 4 });
    expect(signedBytes(null, String)).toBe('-');
    expect(signedBytes(-3, String)).toBe('-3');
    expect(chartRows([point('2026-12-18T12:00:00Z', 1)])[0].t).toBe('2026-12-18 12:00');
  });
});

describe('storage_bucket_usage module', () => {
  it('nests under storage_growth at observability/storage-buckets', () => {
    expect(mod.id).toBe('storage_bucket_usage');
    expect(mod.parent).toBe('storage_growth');
    expect(mod.path).toBe('observability/storage-buckets');
    expect(mod.section).toBe('Observability');
  });
});

describe('storage_bucket_usage page', () => {
  it('shows the series and orphan candidates with generated SQL', async () => {
    mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/storage_bucket_usage/buckets': {
        items: [{ bucket: 'warehouse', sampled_at: '2026-12-18T00:00:00Z', object_count: 10, total_bytes: 2048, truncated: true }],
        total: 1,
      },
      '/api/v1/storage_bucket_usage/series': {
        bucket: 'warehouse',
        prefix: null,
        days: 30,
        points: [point('2026-12-17T00:00:00Z', 1024), point('2026-12-18T00:00:00Z', 3072)],
      },
      '/api/v1/storage_bucket_usage/orphans': {
        items: [
          {
            bucket: 'warehouse', prefix: 'demo/t-1/', fqn: 'iceberg.demo.t', kind: 'table', object_count: 4,
            bytes_under_location: 5000, table_bytes: 4000, orphan_bytes: 1000, truncated: false,
            sql: "ALTER TABLE iceberg.demo.t EXECUTE remove_orphan_files(retention_threshold => '7d')",
            sampled_at: '2026-12-18T00:00:00Z',
          },
          {
            bucket: 'warehouse', prefix: 'demo/gone/', fqn: null, kind: 'unmapped', object_count: 1,
            bytes_under_location: 400, table_bytes: null, orphan_bytes: 400, truncated: false, sql: null,
            sampled_at: '2026-12-18T00:00:00Z',
          },
        ],
        total: 2,
        total_orphan_bytes: 1400,
        executed: false,
      },
    });
    renderPage();
    expect(await screen.findByText('iceberg.demo.t')).toBeInTheDocument();
    expect(screen.getByText(/remove_orphan_files/)).toBeInTheDocument();
    expect(screen.getByText('unmapped / possible orphan')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('+2.0 KB')).toBeInTheDocument());
    expect(screen.getByRole('status')).toHaveTextContent(/lower bound/);
  });

  it('posts a scan when Scan now is clicked', async () => {
    const f = mockFetch({
      '/api/v1/features': FEATURES,
      '/api/v1/storage_bucket_usage/buckets': { items: [], total: 0 },
      '/api/v1/storage_bucket_usage/orphans': { items: [], total: 0, total_orphan_bytes: 0, executed: false },
      '/api/v1/storage_bucket_usage/sample': { stored: 3, buckets: [{ bucket: 'warehouse' }], failed: [] },
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Scan now' }));
    await waitFor(() =>
      expect(f.mock.calls.some(([u, init]) => String(u).endsWith('/storage_bucket_usage/sample') && init?.method === 'POST')).toBe(true),
    );
  });

  it('shows the not-installed state', async () => {
    mockFetch({ '/api/v1/features': [] });
    renderPage();
    expect(await screen.findByText('Storage buckets is not installed')).toBeInTheDocument();
  });
});

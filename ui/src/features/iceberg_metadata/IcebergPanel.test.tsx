import { describe, expect, it, beforeEach, vi } from 'vitest';
import { screen, waitFor, fireEvent } from '@testing-library/react';
import { mockFetch, renderApp } from '../../test/helpers';
import { TableExtensionsView, getTableTabs } from '../../shell/extensions';
import mod from './index';
import IcebergPanel from './IcebergPanel';

const T = { catalog: 'iceberg', schema: 'demo', table: 't' };
const BASE = '/api/v1/iceberg_metadata/iceberg/demo/t';

const summary = {
  snapshot_count: 2,
  last_commit_at: '2026-01-02 10:00:00.000 UTC',
  last_data_commit_at: '2026-01-02 10:00:00.000 UTC',
  total_files: 2,
  total_bytes: 3 * 1024 * 1024,
  total_records: 50,
  avg_file_bytes: 1.5 * 1024 * 1024,
  small_files: 2,
  partitions: 1,
};

const snapshots = {
  columns: [
    { name: 'snapshot_id', type: 'bigint' },
    { name: 'parent_id', type: 'bigint' },
    { name: 'committed_at', type: 'timestamp(6) with time zone' },
    { name: 'operation', type: 'varchar' },
    { name: 'summary', type: 'map(varchar, varchar)' },
  ],
  rows: [
    [2, 1, '2026-01-02 10:00:00.000 UTC', 'append', { 'added-records': '25' }],
    [1, null, '2026-01-01 10:00:00.000 UTC', 'append', { 'added-records': '25' }],
  ],
};

const files = {
  columns: [
    { name: 'file_path', type: 'varchar' },
    { name: 'file_size_in_bytes', type: 'bigint' },
  ],
  rows: [
    ['s3://a.parquet', 1 * 1024 * 1024],
    ['s3://b.parquet', 2 * 1024 * 1024],
  ],
};

beforeEach(() => {
  // registrations from the index import persist for the whole file
  // recharts' ResponsiveContainer needs ResizeObserver, which jsdom lacks
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe('iceberg_metadata UI', () => {
  it('registers the Iceberg table tab only for the iceberg connector', () => {
    expect(mod.id).toBe('iceberg_metadata'); // importing the index registers the tab
    const ice = getTableTabs({ ...T, connector: 'iceberg' }).map((t) => t.id);
    const tpch = getTableTabs({ catalog: 'tpch', schema: 'tiny', table: 'orders', connector: 'tpch' }).map((t) => t.id);
    expect(ice).toContain('iceberg');
    expect(tpch).not.toContain('iceberg');
  });

  it('TableExtensionsView shows the Iceberg tab only on Iceberg tables', () => {
    const { unmount } = renderApp([], '/', <TableExtensionsView table={T} connector="iceberg" />);
    expect(screen.getByRole('tab', { name: 'Iceberg' })).toBeInTheDocument();
    unmount();
    renderApp([], '/', <TableExtensionsView table={{ catalog: 'tpch', schema: 'tiny', table: 'orders' }} connector="tpch" />);
    expect(screen.queryByRole('tab', { name: 'Iceberg' })).toBeNull();
  });

  it('is a Data page at data/iceberg', () => {
    expect(mod.id).toBe('iceberg_metadata');
    expect(mod.section).toBe('Data');
    expect(mod.path).toBe('data/iceberg');
  });

  it('renders summary cards and the snapshot table from the API', async () => {
    mockFetch({
      [`${BASE}/summary`]: summary,
      [`${BASE}/snapshots`]: snapshots,
      [`${BASE}/files`]: files,
    });
    renderApp([], '/', <IcebergPanel table={T} />);
    await waitFor(() => expect(screen.getByText('Current size')).toBeInTheDocument());
    expect(screen.getByText('3.0 MB')).toBeInTheDocument();
    expect(screen.getByText('Small files (<32 MB)')).toBeInTheDocument();
    expect((await screen.findAllByRole('button', { name: 'Query as of' })).length).toBe(2);
    expect(screen.getAllByRole('button', { name: 'Diff vs parent' })).toHaveLength(2);
  });

  it('warns when the median file is small', async () => {
    mockFetch({ [`${BASE}/summary`]: summary, [`${BASE}/snapshots`]: snapshots, [`${BASE}/files`]: files });
    renderApp([], '/', <IcebergPanel table={T} />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Files' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Median file is 1.5 MB');
  });

  it('shows an error when the API rejects the table', async () => {
    mockFetch({ [`${BASE}/summary`]: new Response(JSON.stringify({ detail: 'not an Iceberg catalog' }), { status: 404 }) });
    renderApp([], '/', <IcebergPanel table={T} />);
    expect(await screen.findByText(/not an Iceberg catalog/)).toBeInTheDocument();
  });

  it('shows 64-bit snapshot ids exactly and keeps both action buttons', async () => {
    const big = '4004262296313936964';
    mockFetch({
      [`${BASE}/summary`]: summary,
      [`${BASE}/schema_history`]: { files_scanned: 1, current_schema_id: 0, last_schema_change_at: null, events: [] },
      [`${BASE}/snapshots`]: { ...snapshots, rows: [[big, null, '2026-01-02 10:00:00.000 UTC', 'append', {}]] },
    });
    renderApp([], '/', <IcebergPanel table={T} />);
    expect(await screen.findByText(big)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Query as of' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Diff vs parent' })).toBeInTheDocument();
  });

  it('shows Not an Iceberg table for a plain view', async () => {
    mockFetch({ [`${BASE}/summary`]: { iceberg: false, reason: 'Not an Iceberg table: iceberg.demo.t is a view' } });
    renderApp([], '/', <IcebergPanel table={T} />);
    expect(await screen.findByText('Not an Iceberg table')).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Snapshots' })).toBeNull();
  });

  it('notes the backing table and lists schema changes with a badge', async () => {
    mockFetch({
      [`${BASE}/summary`]: { ...summary, iceberg: true, backing_table: 't__v5' },
      [`${BASE}/snapshots`]: snapshots,
      [`${BASE}/schema_history`]: {
        files_scanned: 6,
        current_schema_id: 0,
        last_schema_change_at: '2026-01-02 16:40:54.000 UTC',
        events: [
          {
            at: '2026-01-02 16:40:54.000 UTC',
            file: 's3://x',
            schema_id: 0,
            changes: [{ change: 'renamed', column: 'account_balance', from: 'acctbal', to: 'account_balance' }],
          },
        ],
      },
    });
    renderApp([], '/', <IcebergPanel table={T} />);
    expect((await screen.findAllByTestId('backing-note'))[0]).toHaveTextContent('t__v5');
    expect(await screen.findByTestId('schema-changed-badge')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('tab', { name: 'Schema history' }));
    expect(await screen.findByText('acctbal')).toBeInTheDocument();
  });
});

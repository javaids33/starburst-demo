import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { api } from '../../shell/api';
import { openInEditor } from '../../shell/trino';
import type { TableRef } from '../../shell/types';
import { DataTable, ErrorState, Spinner, TimeSeriesChart, type Column } from '../../shell/components';
import { PAGE_SIZE, addedRecordsSeries, queryAsOfSql, tablePath, toObjects, type MetaResult, type SnapshotDiff } from './lib';
import { BackingNote, metaColumns } from './MetaTable';

/** Snapshot history: added-records chart, "query as of", and a summary diff against the parent. */
export function SnapshotsView({ table }: { table: TableRef }) {
  const navigate = useNavigate();
  const [diffId, setDiffId] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ['iceberg_metadata', 'kind', table.catalog, table.schema, table.table, 'snapshots', 0],
    queryFn: () => api.get<MetaResult>(tablePath(table, 'snapshots'), { limit: PAGE_SIZE }),
    retry: false,
  });
  const diff = useQuery({
    queryKey: ['iceberg_metadata', 'diff', table.catalog, table.schema, table.table, diffId],
    queryFn: () => api.get<SnapshotDiff>(tablePath(table, `snapshots/${diffId}/diff`)),
    enabled: diffId !== null,
    retry: false,
  });

  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <Spinner label="Loading snapshots" />;

  const base = toObjects(q.data);
  const rows = base.map((r) => ({
    ...r,
    added_records: Number((r.summary as Record<string, unknown> | null)?.['added-records'] ?? 0) || 0,
    actions: null,
  }));
  const columns: Column<Record<string, unknown>>[] = [
    ...metaColumns(q.data).filter((c) => c.key !== 'summary'),
    {
      key: 'actions',
      label: 'actions',
      width: 260,
      render: (_v: unknown, row: Record<string, unknown>) => {
        const id = String(row.snapshot_id);
        return (
          <span className="sk-iceberg-actions">
            <button
              type="button"
              className="sk-btn"
              onClick={() => openInEditor(navigate, queryAsOfSql(table, id), { catalog: table.catalog, schema: table.schema })}
            >
              Query as of
            </button>
            <button type="button" className="sk-btn" onClick={() => setDiffId(id)}>
              Diff vs parent
            </button>
          </span>
        );
      },
    },
  ];

  return (
    <div>
      <BackingNote table={q.data.backing_table} />
      <TimeSeriesChart
        data={addedRecordsSeries(base).slice(-50)}
        series={[{ key: 'added', label: 'Added records' }]}
        x="snapshot"
        kind="bar"
        height={200}
      />
      <DataTable columns={columns} rows={rows} csvName={`${table.table}_snapshots`} emptyText="No snapshots" />
      {diffId !== null && (
        <section aria-label="Snapshot diff" className="sk-iceberg-diff">
          <h4>
            Snapshot {diffId} vs {diff.data ? String(diff.data.against ?? 'empty') : '...'}
          </h4>
          {diff.isLoading && <Spinner label="Comparing summaries" />}
          {diff.error && <ErrorState error={diff.error} />}
          {diff.data && <DiffTable d={diff.data} />}
        </section>
      )}
    </div>
  );
}

type DiffLine = {
  key: string;
  change: 'added' | 'removed' | 'changed';
  from: string;
  to: string;
};

export function diffLines(d: SnapshotDiff): DiffLine[] {
  return [
    ...Object.entries(d.added).map(([key, v]) => ({ key, change: 'added' as const, from: '', to: v })),
    ...Object.entries(d.removed).map(([key, v]) => ({ key, change: 'removed' as const, from: v, to: '' })),
    ...Object.entries(d.changed).map(([key, v]) => ({ key, change: 'changed' as const, from: v.from, to: v.to })),
  ];
}

const DIFF_COLUMNS: Column<DiffLine>[] = [
  { key: 'key', label: 'summary key' },
  { key: 'change', label: 'change' },
  { key: 'from', label: 'from' },
  { key: 'to', label: 'to' },
];

function DiffTable({ d }: { d: SnapshotDiff }) {
  const lines = diffLines(d);
  return (
    <DataTable<DiffLine>
      columns={DIFF_COLUMNS}
      rows={lines}
      csvName={false}
      emptyText="Summaries are identical"
      sortable={false}
    />
  );
}

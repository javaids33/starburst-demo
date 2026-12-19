import { useState } from 'react';
import { DataTable, EmptyState, ErrorState, JsonViewer, Spinner, type Column } from '../../shell/components';
import { useSnapshot, useSnapshots } from './hooks';
import type { SnapshotSummary } from './model';

const columns: Column<SnapshotSummary>[] = [
  { key: 'id', label: 'ID', type: 'number' },
  { key: 'period', label: 'Period' },
  { key: 'generated_at', label: 'Generated', type: 'time' },
  { key: 'pricing_ids', label: 'Pricing', render: (v) => (Array.isArray(v) ? v.join(', ') : '-') },
];

/** Immutable snapshots list; selecting one shows its stored payload. */
export function SnapshotsPanel() {
  const list = useSnapshots();
  const [selected, setSelected] = useState<number | null>(null);
  const detail = useSnapshot(selected);

  return (
    <section className="cb-snapshots" aria-label="Snapshots">
      <h2 className="cb-subhead">Snapshots</h2>
      {list.isLoading && <Spinner label="Loading snapshots" />}
      {list.error && <ErrorState error={list.error} onRetry={() => void list.refetch()} />}
      {list.data &&
        (list.data.items.length === 0 ? (
          <EmptyState title="No snapshots yet" description="Save a snapshot to freeze this month's report." />
        ) : (
          <DataTable<SnapshotSummary>
            columns={columns}
            rows={list.data.items}
            csvName={false}
            height={180}
            onRowClick={(row) => setSelected(row.id)}
          />
        ))}
      {selected != null && (
        <div className="cb-snapshot-detail" data-testid="snapshot-detail">
          {detail.isLoading && <Spinner label="Loading snapshot" />}
          {detail.error && <ErrorState error={detail.error} />}
          {detail.data && <JsonViewer value={detail.data.payload} expandDepth={2} />}
        </div>
      )}
    </section>
  );
}

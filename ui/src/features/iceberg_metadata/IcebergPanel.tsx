import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { TableRef } from '../../shell/types';
import { EmptyState, ErrorState, RelativeTime, Spinner, StatTile, Tabs, fmtBytes, fmtNumber } from '../../shell/components';
import { KINDS, tablePath, type Summary } from './lib';
import './iceberg.css';
import { FilesView } from './FilesView';
import { BackingNote, KindTable } from './MetaTable';
import { SnapshotsView } from './SnapshotsView';
import { SchemaChangedBadge, SchemaHistoryView } from './SchemaHistoryView';

/** Iceberg metadata for one table: summary cards plus one sub-tab per metadata table. */
export default function IcebergPanel({ table }: { table: TableRef }) {
  const summary = useQuery({
    queryKey: ['iceberg_metadata', 'summary', table.catalog, table.schema, table.table],
    queryFn: () => api.get<Summary>(tablePath(table, 'summary')),
    retry: false,
  });

  return (
    <div className="sk-iceberg" data-testid="iceberg-panel">
      {summary.isLoading && <Spinner label="Loading Iceberg metadata" />}
      {summary.error && <ErrorState error={summary.error} />}
      {summary.data && summary.data.iceberg === false && (
        <EmptyState title="Not an Iceberg table" description={summary.data.reason ?? 'This is a plain view.'} />
      )}
      {summary.data && summary.data.iceberg !== false && <BackingNote table={summary.data.backing_table} />}
      {summary.data && summary.data.iceberg !== false && <SchemaChangedBadge table={table} />}
      {summary.data && summary.data.iceberg !== false && <SummaryCards s={summary.data} />}
      {summary.data && summary.data.iceberg !== false && (
        <Tabs
          tabs={KINDS.map((k) => ({
            id: k.id,
            label: k.label,
            content:
              k.id === 'snapshots' ? (
                <SnapshotsView table={table} />
              ) : k.id === 'schema_history' ? (
                <SchemaHistoryView table={table} />
              ) : k.id === 'files' ? (
                <FilesView table={table} />
              ) : (
                <KindTable table={table} kind={k.id} />
              ),
          }))}
        />
      )}
    </div>
  );
}

export function SummaryCards({ s }: { s: Summary }) {
  return (
    <div className="sk-iceberg-summary">
      <StatTile label="Snapshots" value={fmtNumber(s.snapshot_count)} />
      <StatTile label="Current size" value={fmtBytes(s.total_bytes)} />
      <StatTile label="Files" value={fmtNumber(s.total_files)} />
      <StatTile label="Records" value={fmtNumber(s.total_records)} />
      <StatTile label="Avg file size" value={fmtBytes(s.avg_file_bytes)} />
      <StatTile label="Small files (<32 MB)" value={fmtNumber(s.small_files)} />
      <StatTile label="Partitions" value={fmtNumber(s.partitions)} />
      <StatTile label="Last commit" value={s.last_commit_at ? <RelativeTime value={s.last_commit_at} /> : '-'} />
      <StatTile label="Last data commit" value={s.last_data_commit_at ? <RelativeTime value={s.last_data_commit_at} /> : '-'} />
    </div>
  );
}

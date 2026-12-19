import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { TableRef } from '../../shell/types';
import { DataTable, EmptyState, ErrorState, Spinner, type Column } from '../../shell/components';
import { tablePath, type SchemaHistory } from './lib';
import { BackingNote } from './MetaTable';

export function useSchemaHistory(table: TableRef) {
  return useQuery({
    queryKey: ['iceberg_metadata', 'schema_history', table.catalog, table.schema, table.table],
    queryFn: () => api.get<SchemaHistory>(tablePath(table, 'schema_history')),
    retry: false,
  });
}

type Line = {
  at: string;
  schema_id: string;
  change: string;
  column: string;
  from: string;
  to: string;
};

const COLUMNS: Column<Line>[] = [
  { key: 'at', label: 'changed at', type: 'time', width: 180 },
  { key: 'schema_id', label: 'schema id', width: 90 },
  { key: 'change', label: 'change', width: 120 },
  { key: 'column', label: 'column' },
  { key: 'from', label: 'from' },
  { key: 'to', label: 'to' },
];

export function historyLines(h: SchemaHistory): Line[] {
  return h.events.flatMap((e) =>
    e.changes.map((c) => ({
      at: e.at,
      schema_id: String(e.schema_id ?? ''),
      change: c.change.replace('_', ' '),
      column: c.column,
      from: c.from ?? '',
      to: c.to ?? '',
    })),
  );
}

/** Column-level schema changes (rename, add, drop, type) found by diffing consecutive metadata.json files. */
export function SchemaHistoryView({ table }: { table: TableRef }) {
  const q = useSchemaHistory(table);
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <Spinner label="Reading schema versions" />;
  const lines = historyLines(q.data);
  if (lines.length === 0) {
    return (
      <EmptyState
        title="No schema changes"
        description={`The column set is unchanged across the last ${q.data.files_scanned} metadata files.`}
      />
    );
  }
  return (
    <div>
      <BackingNote table={q.data.backing_table} />
      <div className="sk-muted">
        Compared {q.data.files_scanned} metadata files; current Iceberg schema id {String(q.data.current_schema_id ?? '-')}.
        Renames are matched by Iceberg field id.
      </div>
      <DataTable<Line> columns={COLUMNS} rows={lines} csvName={`${table.table}_schema_history`} emptyText="No schema changes" />
    </div>
  );
}

/** Badge for the panel header: when the schema last changed. */
export function SchemaChangedBadge({ table }: { table: TableRef }) {
  const q = useSchemaHistory(table);
  const at = q.data?.last_schema_change_at;
  if (!at) return null;
  const d = new Date(at);
  const label = Number.isNaN(d.getTime()) ? at : d.toLocaleString();
  return (
    <div className="sk-iceberg-schema-badge" data-testid="schema-changed-badge">
      <span className="sk-badge">Schema changed {label}</span>
    </div>
  );
}

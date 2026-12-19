import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { TableRef } from '../../shell/types';
import { DataTable, ErrorState, Spinner, formatCell, type Column } from '../../shell/components';
import { PAGE_SIZE, columnKind, tablePath, toObjects, type MetaResult } from './lib';

/** DataTable columns for a {columns, rows} metadata result (cells holding objects render as JSON). */
export function metaColumns(res: MetaResult): Column<Record<string, unknown>>[] {
  return res.columns.map((c) => {
    const type = columnKind(c.type);
    return {
      key: c.name,
      label: c.name,
      type,
      render: (v: unknown) =>
        v !== null && typeof v === 'object' ? <span className="sk-mono">{JSON.stringify(v)}</span> : formatCell(v, type),
    };
  });
}

/** Generic metadata table with previous/next paging (the API returns no total). */
export function KindTable({ table, kind }: { table: TableRef; kind: string }) {
  const [offset, setOffset] = useState(0);
  const q = useQuery({
    queryKey: ['iceberg_metadata', 'kind', table.catalog, table.schema, table.table, kind, offset],
    queryFn: () => api.get<MetaResult>(tablePath(table, kind), { limit: PAGE_SIZE, offset }),
    retry: false,
    placeholderData: (prev) => prev,
  });
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <Spinner label={`Loading ${kind}`} />;

  const rows = toObjects(q.data);
  return (
    <div>
      <DataTable columns={metaColumns(q.data)} rows={rows} csvName={`${table.table}_${kind}`} emptyText={`No ${kind} rows`} />
      <div className="sk-row">
        <button type="button" className="sk-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
          Previous
        </button>
        <span className="sk-muted">
          rows {rows.length ? offset + 1 : 0}-{offset + rows.length}
        </span>
        <button type="button" className="sk-btn" disabled={rows.length < PAGE_SIZE} onClick={() => setOffset(offset + PAGE_SIZE)}>
          Next
        </button>
      </div>
    </div>
  );
}

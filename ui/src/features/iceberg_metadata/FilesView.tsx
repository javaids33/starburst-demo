import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { TableRef } from '../../shell/types';
import { DataTable, ErrorState, Spinner, TimeSeriesChart, fmtBytes, fmtNumber } from '../../shell/components';
import { SMALL_FILE_BYTES, isSmallFileMedian, median, sizeHistogram, tablePath, toObjects, type MetaResult } from './lib';
import { BackingNote, metaColumns } from './MetaTable';

const FILE_LIMIT = 1000;

/** Current-snapshot files: size histogram, median and a small-files warning. */
export function FilesView({ table }: { table: TableRef }) {
  const q = useQuery({
    queryKey: ['iceberg_metadata', 'files', table.catalog, table.schema, table.table],
    queryFn: () => api.get<MetaResult>(tablePath(table, 'files'), { limit: FILE_LIMIT }),
    retry: false,
  });
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <Spinner label="Loading files" />;

  const rows = toObjects(q.data);
  const sizes = rows.map((r) => Number(r.file_size_in_bytes ?? 0));
  const med = median(sizes);
  return (
    <div>
      <BackingNote table={q.data.backing_table} />
      {rows.length >= FILE_LIMIT && (
        <div className="sk-muted">Histogram and median use the {fmtNumber(FILE_LIMIT)} largest files.</div>
      )}
      {med !== null && isSmallFileMedian(sizes) && (
        <div className="sk-note" role="alert">
          Median file is {fmtBytes(med)}, below {fmtBytes(SMALL_FILE_BYTES)}. Consider compacting this table.
        </div>
      )}
      <TimeSeriesChart
        data={sizeHistogram(sizes)}
        series={[{ key: 'files', label: 'Files' }]}
        x="bucket"
        kind="bar"
        height={200}
        yFormat={(n) => fmtNumber(n)}
      />
      <DataTable columns={metaColumns(q.data)} rows={rows} csvName={`${table.table}_files`} emptyText="No files" />
    </div>
  );
}

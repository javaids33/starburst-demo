import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api, useFeatureInstalled } from '../../shell/api';
import type { TableCtx } from '../../shell/extensions';
import { EmptyState, ErrorState, Spinner, StatTile, TimeSeriesChart, fmtBytes, fmtNumber } from '../../shell/components';
import { DAY_OPTIONS, chartRows, fmtPercent, seriesParams, windowSummary, type Scope } from './model';
import type { SeriesResponse } from './types';

/** Storage tab on an Iceberg table: size, files and snapshots over time (table.connector must be iceberg). */
export default function TableStorageTab({ table }: { table: TableCtx }) {
  const installed = useFeatureInstalled('storage_growth');
  const [days, setDays] = useState<number>(30);
  const scope: Scope = { catalog: table.catalog, schema: table.schema, table: table.table };
  const q = useQuery({
    queryKey: ['storage_growth', 'series', 'table', scope.catalog, scope.schema, scope.table, days],
    queryFn: () => api.get<SeriesResponse>('/storage_growth/series', seriesParams('table', scope, days)),
    enabled: installed,
  });

  if (!installed) return null;
  if (q.isLoading) return <Spinner label="Loading storage history" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;

  const points = q.data?.points ?? [];
  if (points.length === 0) {
    return <EmptyState title="No storage samples yet" description="Samples run hourly on the server." />;
  }
  const summary = windowSummary(points);
  const last = points[points.length - 1];
  return (
    <div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8 }}>
        <span className="muted" style={{ flex: 1 }}>Window</span>
        <select aria-label="Window" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {DAY_OPTIONS.map((d) => (
            <option key={d} value={d}>
              last {d} days
            </option>
          ))}
        </select>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 12, marginBottom: 12 }}>
        <StatTile label="Size" value={fmtBytes(summary.current)} />
        <StatTile
          label="Change"
          value={summary.delta === null ? '-' : `${summary.delta >= 0 ? '+' : '-'}${fmtBytes(Math.abs(summary.delta))}`}
        />
        <StatTile label="Files" value={fmtNumber(last.file_count)} />
        <StatTile label="Small files" value={fmtPercent(last.file_count ? last.small_file_count / last.file_count : null)} />
        <StatTile label="Snapshots" value={fmtNumber(last.snapshot_count)} />
      </div>
      <TimeSeriesChart
        data={chartRows(points)}
        x="t"
        kind="area"
        height={200}
        series={[{ key: 'total_bytes', label: 'Size' }]}
        yFormat={(n) => fmtBytes(n)}
      />
    </div>
  );
}

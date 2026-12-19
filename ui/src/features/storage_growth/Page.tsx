import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, useFeatureInstalled, useFeatures } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  Spinner,
  StatTile,
  TimeSeriesChart,
  errorMessage,
  fmtBytes,
  fmtNumber,
  pushToast,
  relativeTime,
  type Column,
} from '../../shell/components';
import {
  DAY_OPTIONS,
  chartRows,
  fmtPercent,
  isSmallFileHeavy,
  scopeComplete,
  seriesParams,
  windowSummary,
  type Scope,
} from './model';
import type { Level, SeriesResponse, TopItem, TopResponse } from './types';

const LEVELS: Level[] = ['catalog', 'schema', 'table'];
const FEATURE_ID = 'storage_growth';

const TOP_COLUMNS: Column<TopItem & Record<string, unknown>>[] = [
  { key: 'fqn', label: 'Table', width: 320 },
  { key: 'total_bytes', label: 'Size', type: 'bytes' },
  {
    key: 'growth_7d_bytes',
    label: 'Growth 7d',
    type: 'bytes',
    render: (v) => (typeof v === 'number' ? `${v >= 0 ? '+' : '-'}${fmtBytes(Math.abs(v))}` : '-'),
  },
  { key: 'file_count', label: 'Files', type: 'number' },
  {
    key: 'small_file_count',
    label: 'Small files',
    render: (v, row) => (
      <span>
        {fmtNumber(Number(v))} <span className="muted">({fmtPercent(row.small_file_ratio as number | null)})</span>
        {isSmallFileHeavy(row) ? (
          <span className="badge" style={{ marginLeft: 6, color: 'var(--warn)' }} title="Most files are under 32 MiB">
            many small files
          </span>
        ) : null}
      </span>
    ),
  },
  { key: 'snapshot_count', label: 'Snapshots', type: 'number' },
  { key: 'sampled_at', label: 'Sampled', type: 'time', render: (v) => (typeof v === 'string' ? relativeTime(v) : '-') },
];

export default function Page() {
  const features = useFeatures();
  const installed = useFeatureInstalled(FEATURE_ID);
  const qc = useQueryClient();
  const [level, setLevel] = useState<Level>('catalog');
  const [scope, setScope] = useState<Scope>({ catalog: '', schema: '', table: '' });
  const [days, setDays] = useState<number>(30);
  const [by, setBy] = useState<'bytes' | 'growth_7d'>('bytes');

  const top = useQuery({
    queryKey: ['storage_growth', 'top', by],
    queryFn: () => api.get<TopResponse>('/storage_growth/top', { by, limit: 50 }),
    enabled: installed,
  });

  const canQuery = installed && scopeComplete(level, scope);
  const series = useQuery({
    queryKey: ['storage_growth', 'series', level, scope.catalog, scope.schema, scope.table, days],
    queryFn: () => api.get<SeriesResponse>('/storage_growth/series', seriesParams(level, scope, days)),
    enabled: canQuery,
  });

  const sample = useMutation({
    mutationFn: () => api.post<{ stored: number; sampled: number; failed: string[] }>('/storage_growth/sample'),
    onSuccess: (r) => {
      pushToast(`Sampled ${r.stored} of ${r.sampled} tables`, 'info');
      qc.invalidateQueries({ queryKey: ['storage_growth'] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const catalogs = useMemo(
    () => [...new Set((top.data?.items ?? []).map((i) => i.catalog))].sort(),
    [top.data],
  );

  if (features.isLoading) return <Spinner label="Loading features" />;
  if (!installed) {
    return (
      <>
        <PageHeader title="Storage growth" subtitle="Iceberg table size trends" />
        <EmptyState title="Storage growth is not installed" description="The storage_growth feature is not loaded on this server." />
      </>
    );
  }

  const points = series.data?.points ?? [];
  const summary = windowSummary(points);
  const last = points.length ? points[points.length - 1] : null;
  const setField = (field: keyof Scope, value: string) => setScope((s) => ({ ...s, [field]: value }));
  const drillTo = (item: TopItem) => {
    setScope({ catalog: item.catalog, schema: item.schema, table: item.table });
    setLevel('table');
  };
  const rows = (top.data?.items ?? []).map((i) => ({ ...i }) as TopItem & Record<string, unknown>);

  return (
    <>
      <PageHeader
        title="Storage growth"
        subtitle="Iceberg table sizes sampled from $files and $snapshots metadata (hourly)"
        actions={
          <button type="button" onClick={() => sample.mutate()} disabled={sample.isPending}>
            {sample.isPending ? 'Sampling...' : 'Sample now'}
          </button>
        }
      />

      <div className="toolbar" role="group" aria-label="Scope" style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
        <div role="group" aria-label="Level">
          {LEVELS.map((l) => (
            <button key={l} type="button" aria-pressed={level === l} onClick={() => setLevel(l)} style={{ fontWeight: level === l ? 600 : 400 }}>
              {l}
            </button>
          ))}
        </div>
        <input aria-label="Catalog" list="storage-growth-catalogs" placeholder="catalog" value={scope.catalog} onChange={(e) => setField('catalog', e.target.value)} />
        <datalist id="storage-growth-catalogs">
          {catalogs.map((c) => (
            <option key={c} value={c} />
          ))}
        </datalist>
        {level !== 'catalog' && (
          <input aria-label="Schema" placeholder="schema" value={scope.schema} onChange={(e) => setField('schema', e.target.value)} />
        )}
        {level === 'table' && (
          <input aria-label="Table" placeholder="table" value={scope.table} onChange={(e) => setField('table', e.target.value)} />
        )}
        <select aria-label="Window" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {DAY_OPTIONS.map((d) => (
            <option key={d} value={d}>
              last {d} days
            </option>
          ))}
        </select>
      </div>

      {sample.isError && <ErrorState error={sample.error} />}

      {!scopeComplete(level, scope) ? (
        <EmptyState title="Pick a scope" description="Enter a catalog (and schema, or table) or click a row in the table below." />
      ) : series.isLoading ? (
        <Spinner label="Loading samples" />
      ) : series.isError ? (
        <ErrorState error={series.error} onRetry={() => series.refetch()} />
      ) : points.length === 0 ? (
        <EmptyState title="No samples yet" description="Samples run hourly. Use Sample now to take one." />
      ) : (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 12, marginBottom: 12 }}>
            <StatTile label="Current size" value={fmtBytes(summary.current)} />
            <StatTile
              label={`Change, last ${days} days`}
              value={summary.delta === null ? '-' : `${summary.delta >= 0 ? '+' : '-'}${fmtBytes(Math.abs(summary.delta))}`}
            />
            <StatTile label="Files" value={fmtNumber(last?.file_count)} />
            <StatTile
              label="Small files"
              value={fmtPercent(last && last.file_count ? last.small_file_count / last.file_count : null)}
            />
          </div>
          <TimeSeriesChart
            data={chartRows(points)}
            x="t"
            kind="area"
            height={260}
            series={[{ key: 'total_bytes', label: 'Size' }]}
            yFormat={(n) => fmtBytes(n)}
          />
        </>
      )}

      <div style={{ marginTop: 16, display: 'flex', alignItems: 'center', gap: 8 }}>
        <h3 style={{ margin: 0, flex: 1 }}>Top tables</h3>
        <button type="button" aria-pressed={by === 'bytes'} onClick={() => setBy('bytes')}>
          Largest
        </button>
        <button type="button" aria-pressed={by === 'growth_7d'} onClick={() => setBy('growth_7d')}>
          Fastest growing
        </button>
      </div>
      {top.isError ? (
        <ErrorState error={top.error} onRetry={() => top.refetch()} />
      ) : (
        <DataTable<TopItem & Record<string, unknown>>
          columns={TOP_COLUMNS}
          rows={rows}
          height={420}
          csvName="storage-growth-top"
          emptyText="No samples yet"
          onRowClick={(row) => drillTo(row)}
        />
      )}
      {top.data && <div className="muted" style={{ marginTop: 6 }}>{`${top.data.total} tables sampled`}</div>}
    </>
  );
}

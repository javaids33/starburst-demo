import { useState } from 'react';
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
import { DAY_OPTIONS, chartRows, seriesParams, signedBytes, windowSummary } from './model';
import type { BucketsResponse, OrphanItem, OrphansResponse, SeriesResponse } from './types';

const FEATURE_ID = 'storage_bucket_usage';
type Row = OrphanItem & Record<string, unknown>;

function copy(text: string) {
  try {
    void navigator.clipboard.writeText(text);
    pushToast('SQL copied', 'info');
  } catch {
    pushToast('Copy failed; select the SQL manually', 'error');
  }
}

const COLUMNS: Column<Row>[] = [
  {
    key: 'fqn',
    label: 'Table / prefix',
    width: 320,
    render: (v, row) =>
      v ? (
        String(v)
      ) : (
        <span>
          {`${row.bucket}/${row.prefix}`} <span className="badge" style={{ color: 'var(--warn)' }}>unmapped / possible orphan</span>
        </span>
      ),
  },
  { key: 'bytes_under_location', label: 'Under location', type: 'bytes' },
  {
    key: 'table_bytes',
    label: 'Live table bytes',
    render: (v) => (typeof v === 'number' ? fmtBytes(v) : '-'),
  },
  {
    key: 'orphan_bytes',
    label: 'Orphan estimate',
    type: 'bytes',
    render: (v, row) => (
      <span>
        {fmtBytes(Number(v))}
        {row.truncated ? (
          <span className="badge" style={{ marginLeft: 6 }} title="Bucket listing hit the object cap">
            truncated
          </span>
        ) : null}
      </span>
    ),
  },
  { key: 'object_count', label: 'Objects', type: 'number' },
  {
    key: 'sql',
    label: 'Cleanup SQL (not executed)',
    width: 420,
    render: (v) =>
      typeof v === 'string' ? (
        <span>
          <code>{v}</code>{' '}
          <button type="button" onClick={() => copy(v)}>
            Copy
          </button>
        </span>
      ) : (
        <span className="muted">review manually</span>
      ),
  },
];

export default function Page() {
  const features = useFeatures();
  const installed = useFeatureInstalled(FEATURE_ID);
  const qc = useQueryClient();
  const [selected, setSelected] = useState('');
  const [prefix, setPrefix] = useState('');
  const [days, setDays] = useState<number>(30);

  const buckets = useQuery({
    queryKey: [FEATURE_ID, 'buckets'],
    queryFn: () => api.get<BucketsResponse>('/storage_bucket_usage/buckets'),
    enabled: installed,
  });
  const bucket = selected || buckets.data?.items[0]?.bucket || '';
  const series = useQuery({
    queryKey: [FEATURE_ID, 'series', bucket, prefix, days],
    queryFn: () => api.get<SeriesResponse>('/storage_bucket_usage/series', seriesParams(bucket, prefix, days)),
    enabled: installed && !!bucket,
  });
  const orphans = useQuery({
    queryKey: [FEATURE_ID, 'orphans'],
    queryFn: () => api.get<OrphansResponse>('/storage_bucket_usage/orphans'),
    enabled: installed,
  });
  const sample = useMutation({
    mutationFn: () => api.post<{ stored: number; buckets: unknown[]; failed: string[] }>('/storage_bucket_usage/sample'),
    onSuccess: (r) => {
      pushToast(`Scanned ${r.buckets.length} bucket(s), ${r.stored} prefixes`, 'info');
      qc.invalidateQueries({ queryKey: [FEATURE_ID] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  if (features.isLoading) return <Spinner label="Loading features" />;
  if (!installed) {
    return (
      <>
        <PageHeader title="Storage buckets" subtitle="Object-store usage and orphan files" />
        <EmptyState title="Storage buckets is not installed" description="The storage_bucket_usage feature is not loaded on this server." />
      </>
    );
  }

  const points = series.data?.points ?? [];
  const summary = windowSummary(points);
  const current = buckets.data?.items.find((b) => b.bucket === bucket);
  const rows = (orphans.data?.items ?? []).map((i) => ({ ...i }) as Row);

  return (
    <>
      <PageHeader
        title="Storage buckets"
        subtitle="Object-store usage per bucket (daily listing) and orphan-file estimates per Iceberg table"
        actions={
          <button type="button" onClick={() => sample.mutate()} disabled={sample.isPending}>
            {sample.isPending ? 'Scanning...' : 'Scan now'}
          </button>
        }
      />

      <div className="toolbar" role="group" aria-label="Scope" style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
        <select aria-label="Bucket" value={bucket} onChange={(e) => setSelected(e.target.value)}>
          {(buckets.data?.items ?? []).map((b) => (
            <option key={b.bucket} value={b.bucket}>
              {b.bucket}
            </option>
          ))}
        </select>
        <input aria-label="Prefix" placeholder="prefix, e.g. demo/" value={prefix} onChange={(e) => setPrefix(e.target.value)} />
        <select aria-label="Window" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {DAY_OPTIONS.map((d) => (
            <option key={d} value={d}>
              last {d} days
            </option>
          ))}
        </select>
      </div>

      {buckets.isError ? (
        <ErrorState error={buckets.error} onRetry={() => buckets.refetch()} />
      ) : !bucket ? (
        <EmptyState title="No bucket samples yet" description="Buckets are listed daily. Use Scan now to take one." />
      ) : series.isLoading ? (
        <Spinner label="Loading samples" />
      ) : series.isError ? (
        <ErrorState error={series.error} onRetry={() => series.refetch()} />
      ) : (
        <>
          {current?.truncated && (
            <div className="muted" role="status" style={{ marginBottom: 8 }}>
              This bucket has more objects than the listing cap; totals are a lower bound.
            </div>
          )}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 12, marginBottom: 12 }}>
            <StatTile label="Current size" value={summary.current === null ? '-' : fmtBytes(summary.current)} />
            <StatTile label={`Change, last ${days} days`} value={signedBytes(summary.delta, fmtBytes)} />
            <StatTile label="Objects" value={fmtNumber(points.length ? points[points.length - 1].object_count : null)} />
            <StatTile label="Orphan estimate" value={fmtBytes(orphans.data?.total_orphan_bytes ?? 0)} />
          </div>
          {points.length === 0 ? (
            <EmptyState title="No samples in this window" description="Try a different prefix or window." />
          ) : (
            <TimeSeriesChart
              data={chartRows(points)}
              x="t"
              kind="area"
              height={260}
              series={[{ key: 'total_bytes', label: 'Size' }]}
              yFormat={(n) => fmtBytes(n)}
            />
          )}
        </>
      )}

      <h3 style={{ marginTop: 16 }}>Orphan candidates</h3>
      <div className="muted" style={{ marginBottom: 6 }}>
        Estimate = bytes under the table location minus live table bytes (includes metadata files). Cleanup SQL is generated, never run
        from here.
      </div>
      {orphans.isError ? (
        <ErrorState error={orphans.error} onRetry={() => orphans.refetch()} />
      ) : (
        <DataTable<Row> columns={COLUMNS} rows={rows} height={360} csvName="storage-orphans" emptyText="No orphan candidates" />
      )}
      {orphans.data?.items[0] && <div className="muted" style={{ marginTop: 6 }}>{`Sampled ${relativeTime(orphans.data.items[0].sampled_at)}`}</div>}
    </>
  );
}

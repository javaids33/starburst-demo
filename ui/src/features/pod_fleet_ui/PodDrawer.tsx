import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  DataTable,
  Drawer,
  EmptyState,
  ErrorState,
  KeyValueList,
  RelativeTime,
  Spinner,
  TimeSeriesChart,
  fmtDuration,
  fmtNumber,
  type Column,
} from '../../shell/components';
import { LagBadge, PodStatusBadge } from './badges';
import {
  REFRESH_MS,
  aliasRows,
  lagChartData,
  type AliasRow,
  type FreshnessSample,
  type PodDetail,
} from './lib';

export interface PodDrawerProps {
  podId: string;
  /** latest freshness samples for every pod (from the fleet page query) */
  samples: FreshnessSample[];
  onClose: () => void;
}

const ALIAS_COLUMNS: Column<AliasRow>[] = [
  { key: 'alias', label: 'Alias', width: 200 },
  { key: 'served_snapshot_id', label: 'Served snapshot', type: 'number', width: 130 },
  { key: 'head_snapshot_id', label: 'Head snapshot', type: 'number', width: 130 },
  { key: 'lag_snapshots', label: 'Lag (snapshots)', type: 'number', width: 120 },
  { key: 'lag_seconds', label: 'Lag', type: 'duration', width: 90, render: (v) => fmtDuration(v as number | null) },
  { key: 'state', label: 'State', width: 100, render: (v) => <LagBadge state={String(v)} /> },
  { key: 'loaded_rows', label: 'Rows', type: 'number', width: 100, render: (v) => fmtNumber(v as number | null) },
  { key: 'row_filter', label: 'Row filter', width: 200, render: (v) => (v ? <span className="sk-mono">{String(v)}</span> : '-') },
  { key: 'policy_version', label: 'Policy version', width: 130 },
];

export default function PodDrawer({ podId, samples, onClose }: PodDrawerProps) {
  const detail = useQuery({
    queryKey: ['pod_fleet_ui', 'pod', podId],
    queryFn: () => api.get<PodDetail>(`/pod_registry/${encodeURIComponent(podId)}`),
    refetchInterval: REFRESH_MS,
  });

  const podSamples = useMemo(() => samples.filter((s) => s.pod_id === podId), [samples, podId]);
  const rows = useMemo(() => aliasRows(detail.data?.tables ?? [], podSamples), [detail.data, podSamples]);

  const [picked, setPicked] = useState<string | null>(null);
  const selectedFqn = picked && rows.some((r) => r.fqn === picked) ? picked : rows[0]?.fqn ?? null;

  const history = useQuery({
    queryKey: ['pod_fleet_ui', 'history', podId, selectedFqn],
    queryFn: () => api.get<{ items: FreshnessSample[] }>('/pod_freshness/history', { pod_id: podId, table: selectedFqn ?? '', limit: 500 }),
    enabled: !!selectedFqn,
    refetchInterval: REFRESH_MS,
  });

  const pod = detail.data;

  return (
    <Drawer open onClose={onClose} title={pod ? `Pod: ${pod.name}` : 'Pod'} width={760}>
      {detail.isLoading && <Spinner label="Loading pod" />}
      {detail.error && <ErrorState error={detail.error} onRetry={() => void detail.refetch()} />}
      {pod && (
        <div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 12 }}>
            <PodStatusBadge status={pod.status} />
            <span className="sk-muted">{pod.tenant}</span>
          </div>
          <KeyValueList
            items={[
              { label: 'Version', value: pod.version ?? '-' },
              { label: 'Endpoint', value: pod.endpoint ? <span className="sk-mono">{pod.endpoint}</span> : '-' },
              { label: 'Owner', value: pod.owner ?? '-' },
              { label: 'Heartbeat interval', value: fmtDuration(pod.heartbeat_interval_s) },
              { label: 'Last heartbeat', value: pod.last_heartbeat ? <RelativeTime value={pod.last_heartbeat} /> : '-' },
              { label: 'Registered', value: pod.registered_at ? <RelativeTime value={pod.registered_at} /> : '-' },
            ]}
          />

          <h3 style={{ margin: '16px 0 6px' }}>Served tables</h3>
          {rows.length === 0 ? (
            <EmptyState title="No tables served" description="This pod has not reported any tables yet." />
          ) : (
            <DataTable columns={ALIAS_COLUMNS} rows={rows} height={Math.min(320, 40 + rows.length * 28)} csvName={`pod-${pod.name}`} />
          )}

          {selectedFqn && (
            <div style={{ marginTop: 16 }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
                <h3 style={{ margin: 0 }}>Lag history</h3>
                <select aria-label="Table" value={selectedFqn} onChange={(e) => setPicked(e.target.value)}>
                  {rows.map((r) => (
                    <option key={r.fqn} value={r.fqn}>
                      {r.alias}
                    </option>
                  ))}
                </select>
              </div>
              {history.isLoading && <Spinner label="Loading history" />}
              {history.error && <ErrorState error={history.error} onRetry={() => void history.refetch()} />}
              {history.data && history.data.items.length === 0 && (
                <EmptyState title="No samples yet" description="The freshness worker samples every 30 seconds." />
              )}
              {history.data && history.data.items.length > 0 && (
                <TimeSeriesChart
                  data={lagChartData(history.data.items)}
                  series={[{ key: 'lag_seconds', label: 'Lag (s)' }]}
                  x="t"
                  kind="line"
                  height={200}
                  yFormat={(n) => fmtDuration(n)}
                />
              )}
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}

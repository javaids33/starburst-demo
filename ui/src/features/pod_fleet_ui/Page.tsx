import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api, useFeatureInstalled, useFeatures } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  RelativeTime,
  Spinner,
  errorMessage,
  type Column,
} from '../../shell/components';
import PodDrawer from './PodDrawer';
import { LagBadge, PodStatusBadge } from './badges';
import { REFRESH_MS, fleetRows, lagLabel, type FleetRow, type FreshnessSample, type ListResult, type PodSummary } from './lib';

export const NEW_POD_PATH = '/data/pods/new';

const COLUMNS: Column<FleetRow>[] = [
  { key: 'name', label: 'Pod', width: 180 },
  { key: 'tenant', label: 'Tenant', width: 120 },
  { key: 'version', label: 'Version', width: 90 },
  {
    key: 'status',
    label: 'Status',
    width: 100,
    render: (v) => <PodStatusBadge status={String(v ?? '')} />,
  },
  {
    key: 'last_heartbeat',
    label: 'Last heartbeat',
    width: 140,
    render: (v) => (v ? <RelativeTime value={String(v)} /> : '-'),
  },
  { key: 'tables', label: 'Tables', type: 'number', width: 70 },
  {
    key: 'lag_state',
    label: 'Worst lag',
    width: 120,
    render: (v, row) => (
      <span title={lagLabel(row.lag_state, row.lag_snapshots, row.lag_seconds)}>
        <LagBadge state={v == null ? null : String(v)} />
      </span>
    ),
  },
  { key: 'lag_seconds', label: 'Lag (s)', type: 'number', width: 90 },
];

export default function PodsFleetPage() {
  const features = useFeatures();
  const hasRegistry = useFeatureInstalled('pod_registry');
  const hasFreshness = useFeatureInstalled('pod_freshness');
  const [selected, setSelected] = useState<string | null>(null);

  const pods = useQuery({
    queryKey: ['pod_fleet_ui', 'pods'],
    queryFn: () => api.get<ListResult<PodSummary>>('/pod_registry'),
    enabled: hasRegistry,
    refetchInterval: REFRESH_MS,
  });

  const current = useQuery({
    queryKey: ['pod_fleet_ui', 'current'],
    queryFn: () => api.get<ListResult<FreshnessSample>>('/pod_freshness/current'),
    enabled: hasFreshness,
    refetchInterval: REFRESH_MS,
  });

  const samples = useMemo(() => current.data?.items ?? [], [current.data]);
  const rows = useMemo(() => fleetRows(pods.data?.items ?? [], samples), [pods.data, samples]);

  if (features.isLoading) return <Spinner label="Loading features" />;

  return (
    <div>
      <PageHeader
        title="Pods"
        subtitle="Embedded data pods: status, served tables and snapshot lag vs the Iceberg head"
        actions={
          hasRegistry ? (
            <Link to={NEW_POD_PATH} className="sk-btn">
              New pod config
            </Link>
          ) : undefined
        }
      />
      {!hasRegistry && (
        <EmptyState title="Pod registry is not installed" description="Enable the pod_registry service to see embedded data pods here." />
      )}
      {hasRegistry && pods.isLoading && <Spinner label="Loading pods" />}
      {hasRegistry && pods.error && <ErrorState error={pods.error} onRetry={() => void pods.refetch()} />}
      {hasRegistry && pods.data && rows.length === 0 && (
        <EmptyState
          title="No pods registered yet"
          description="Register an embedded data pod and its status, tables and snapshot lag will show up here."
          action={<Link to={NEW_POD_PATH} className="sk-btn">Create a pod config</Link>}
        />
      )}
      {hasRegistry && pods.data && rows.length > 0 && (
        <>
          {hasFreshness && current.error && (
            <div className="sk-muted" role="alert">
              Snapshot lag unavailable: {errorMessage(current.error)}
            </div>
          )}
          <DataTable
            columns={COLUMNS}
            rows={rows}
            height={480}
            csvName="pods"
            onRowClick={(row) => setSelected(String(row.pod_id))}
            emptyText="No pods"
          />
        </>
      )}
      {selected && <PodDrawer podId={selected} samples={samples} onClose={() => setSelected(null)} />}
    </div>
  );
}

import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api, useFeatureInstalled } from '../../shell/api';
import { BarList, EmptyState, ErrorState, Spinner, StatTile, fmtBytes, fmtNumber, fmtUsd } from '../../shell/components';
import { REFRESH_MS, itemsOf, totalOf, useClusterSummary } from './overview';

/** Each panel renders only when its feature is installed (useFeatureInstalled); no request is made otherwise. */

function PanelFrame({ title, href, children }: { title: string; href?: string; children: ReactNode }) {
  return (
    <section className="obs-panel" aria-label={title}>
      <header className="obs-panel-head">
        <h2>{title}</h2>
        {href && <Link to={`/${href}`}>Open</Link>}
      </header>
      <div className="obs-panel-body">{children}</div>
    </section>
  );
}

function usePanelQuery<T>(key: string, path: string, params: Record<string, string | number>, enabled: boolean) {
  return useQuery({
    queryKey: ['obs_dashboard', 'optional', key, params],
    queryFn: () => api.get<T>(path, params),
    enabled,
    refetchInterval: REFRESH_MS,
    retry: false,
  });
}

function Loading({ error, loading, children }: { error: unknown; loading: boolean; children: ReactNode }) {
  if (error) return <ErrorState error={error} />;
  if (loading) return <Spinner />;
  return <>{children}</>;
}

export function ClusterPanel() {
  const installed = useFeatureInstalled('cluster_overview');
  const q = useClusterSummary(installed);
  if (!installed) return null;
  return (
    <PanelFrame title="Cluster" href="cluster">
      <Loading error={q.error} loading={q.isLoading}>
        <div className="obs-tiles">
          <StatTile label="Running" value={fmtNumber(num(q.data?.running))} href="/cluster" />
          <StatTile label="Queued" value={fmtNumber(num(q.data?.queued))} href="/cluster" />
          <StatTile label="Active nodes" value={fmtNumber(num(q.data?.active_nodes))} href="/cluster" />
        </div>
      </Loading>
    </PanelFrame>
  );
}

export function StoragePanel() {
  const installed = useFeatureInstalled('storage_growth');
  const q = usePanelQuery<unknown>('storage', '/storage_growth/top', { by: 'bytes', limit: 5 }, installed);
  if (!installed) return null;
  const items = itemsOf<Record<string, unknown>>(q.data);
  return (
    <PanelFrame title="Largest tables" href="observability/storage">
      <Loading error={q.error} loading={q.isLoading}>
        {items.length === 0 ? (
          <EmptyState title="No storage samples yet" />
        ) : (
          <BarList
            items={items.map((r) => ({
              label: String(r.fqn ?? r.table ?? '?'),
              value: num(r.total_bytes ?? r.bytes),
            }))}
            format={(n) => fmtBytes(n)}
          />
        )}
      </Loading>
    </PanelFrame>
  );
}

export function FreshnessPanel() {
  const installed = useFeatureInstalled('freshness');
  const q = usePanelQuery<unknown>('freshness', '/freshness/', { stale_minutes: 60 }, installed);
  if (!installed) return null;
  return (
    <PanelFrame title="Freshness" href="observability/freshness">
      <Loading error={q.error} loading={q.isLoading}>
        <StatTile label="Stale tables (60 min)" value={fmtNumber(totalOf(q.data))} href="/observability/freshness" />
      </Loading>
    </PanelFrame>
  );
}

export function IncidentsPanel() {
  const installed = useFeatureInstalled('incidents');
  const q = usePanelQuery<unknown>('incidents', '/incidents/', { status: 'open' }, installed);
  if (!installed) return null;
  return (
    <PanelFrame title="Incidents" href="observability/incidents">
      <Loading error={q.error} loading={q.isLoading}>
        <StatTile label="Open incidents" value={fmtNumber(totalOf(q.data))} href="/observability/incidents" />
      </Loading>
    </PanelFrame>
  );
}

interface RefreshJob {
  name?: string;
  consecutive_failures?: number;
}

export function RefreshesPanel() {
  const installed = useFeatureInstalled('refresh_history');
  const q = usePanelQuery<unknown>('refreshes', '/refresh_history/jobs', {}, installed);
  if (!installed) return null;
  const failing = itemsOf<RefreshJob>(q.data).filter((j) => num(j.consecutive_failures) > 0).length;
  return (
    <PanelFrame title="Scheduled refreshes" href="observability/refreshes">
      <Loading error={q.error} loading={q.isLoading}>
        <StatTile label="Failing jobs" value={fmtNumber(failing)} href="/observability/refreshes" />
      </Loading>
    </PanelFrame>
  );
}

interface CostSummary {
  cluster_cost?: number;
  allocated?: number;
  unallocated?: number;
}

export function CostPanel({ since }: { since: string }) {
  const installed = useFeatureInstalled('cost_model');
  const q = usePanelQuery<CostSummary>('cost', '/cost_model/summary', { since, group_by: 'user' }, installed);
  if (!installed) return null;
  return (
    <PanelFrame title="Cost" href="insights/cost">
      <Loading error={q.error} loading={q.isLoading}>
        <div className="obs-tiles">
          <StatTile label="Cluster cost" value={fmtUsd(q.data?.cluster_cost ?? null)} href="/insights/cost" />
          <StatTile label="Unallocated" value={fmtUsd(q.data?.unallocated ?? null)} href="/insights/cost" />
        </div>
      </Loading>
    </PanelFrame>
  );
}

interface BreakdownRow {
  key?: string;
  queries?: number;
}

export function WorkloadPanel({ since }: { since: string }) {
  const installed = useFeatureInstalled('workload_classifier');
  const q = usePanelQuery<unknown>(
    'workload',
    '/workload_classifier/breakdown',
    { group_by: 'type', since, bucket: 'day' },
    installed,
  );
  if (!installed) return null;
  const byKey = new Map<string, number>();
  for (const r of itemsOf<BreakdownRow>(q.data)) {
    const k = r.key ?? 'unclassified';
    byKey.set(k, (byKey.get(k) ?? 0) + num(r.queries));
  }
  const items = [...byKey.entries()].map(([label, value]) => ({ label, value })).sort((a, b) => b.value - a.value);
  return (
    <PanelFrame title="Workload types" href="insights/workload-types">
      <Loading error={q.error} loading={q.isLoading}>
        {items.length === 0 ? <EmptyState title="No classified queries" /> : <BarList items={items} />}
      </Loading>
    </PanelFrame>
  );
}

export function SchedulesPanel() {
  const installed = useFeatureInstalled('schedules');
  const q = usePanelQuery<unknown>('schedules', '/schedules', {}, installed);
  if (!installed) return null;
  const enabled = itemsOf<{ enabled?: boolean }>(q.data).filter((s) => s.enabled !== false).length;
  return (
    <PanelFrame title="Schedules" href="workflows/schedules">
      <Loading error={q.error} loading={q.isLoading}>
        <StatTile label="Enabled schedules" value={fmtNumber(enabled)} href="/workflows/schedules" />
      </Loading>
    </PanelFrame>
  );
}

export function OptionalPanels({ since }: { since: string }) {
  return (
    <div className="obs-panels">
      <ClusterPanel />
      <StoragePanel />
      <FreshnessPanel />
      <IncidentsPanel />
      <RefreshesPanel />
      <CostPanel since={since} />
      <WorkloadPanel since={since} />
      <SchedulesPanel />
    </div>
  );
}

/** Coerce an unknown JSON value to a finite number (0 when absent). */
export function num(v: unknown): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : 0;
}

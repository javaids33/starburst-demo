import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { BarList, ErrorState, Spinner, fmtNumber } from '../../shell/components';
import { SeriesChart } from './Chart';
import { MetricCard, Rows, Stat } from './Card';
import { fmtInt, pct } from './model';
import type { PlaneResponse, Point } from './types';

/* eslint-disable @typescript-eslint/no-explicit-any */
export default function GovTab({ days }: { days: number }) {
  const q = useQuery({ queryKey: ['platform_metrics', 'governance', days], queryFn: () => api.get<PlaneResponse>('/platform_metrics/governance', { days }) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const m = q.data?.metrics ?? {};
  const d = m.access_denied, g = m.grant_churn, w = m.worksheet_usage, j = m.job_reliability, p = m.platform_jobs;
  return (
    <div className="pm-grid">
      <MetricCard m={d}>
        <div className="pm-stats">
          <Stat label="Denied (all)" value={fmtInt(d?.totals?.denied_total)} hint={`${pct(d?.totals?.combined_rate, 2)} of gated actions`} />
          <Stat label="Users denied" value={fmtInt(d?.totals?.denied_users)} />
          <Stat label="Denied queries" value={fmtInt(d?.totals?.denied_queries)} hint={`${pct(d?.totals?.rate, 2)} of queries`} />
          <Stat label="API 403" value={fmtInt(d?.totals?.api_403)} />
          <Stat label="Write-guard 422" value={fmtInt(d?.totals?.api_422)} />
          <Stat label="API 401" value={fmtInt(d?.totals?.api_401)} />
        </div>
        <SeriesChart
          data={(d?.series ?? []) as Point[]}
          series={[{ key: 'denied_queries', label: 'denied queries', kind: 'bar', color: 'var(--danger)' }, { key: 'api_403', label: 'API 403', kind: 'bar', color: 'var(--warn)' }, { key: 'api_422', label: 'write guard 422', kind: 'bar', color: 'var(--accent)' }]}
          height={160}
        />
        <div className="pm-two">
          <BarList items={(d?.top_users ?? []).map((u: any) => ({ label: u.user, value: u.denied }))} />
          <BarList items={[...(d?.top_endpoints ?? []).map((e: any) => ({ label: e.endpoint, value: e.denied })), ...(d?.top_tables ?? []).map((t: any) => ({ label: t.table, value: t.denied }))]} />
        </div>
        <p className="sk-muted pm-note">{d?.api_note}</p>
      </MetricCard>

      <MetricCard m={g}>
        <div className="pm-stats">
          <Stat label="Grants" value={fmtInt(g?.current?.grants)} />
          <Stat label="Team members" value={fmtInt(g?.current?.members)} />
          <Stat label="Mappings" value={fmtInt(g?.current?.mappings)} />
          <Stat label="Changes in window" value={fmtInt(g?.total_changes)} />
        </div>
        <SeriesChart data={(g?.series ?? []) as Point[]} series={[{ key: 'grant', kind: 'bar', stack: 'c' }, { key: 'member', kind: 'bar', stack: 'c' }, { key: 'mapping', kind: 'bar', stack: 'c' }]} height={150} seeded={g?.seeded} />
        <Rows
          rows={g?.recent ?? []}
          empty="No changes recorded yet"
          cols={[
            { key: 'ts', label: 'when', render: (x: any) => String(x.ts).replace('T', ' ').slice(0, 16) },
            { key: 'kind', label: 'kind' },
            { key: 'action', label: 'action' },
            { key: 'subject', label: 'subject' },
            { key: 'simulated', label: '', render: (x: any) => (x.simulated ? <span className="sk-badge" data-tone="warn">seeded</span> : null) },
          ]}
        />
      </MetricCard>

      <MetricCard m={w}>
        <div className="pm-stats">
          <Stat label="Saved queries" value={fmtInt(w?.totals?.saved)} hint={`${fmtInt(w?.totals?.shared)} shared`} />
          <Stat label="Editor runs" value={fmtInt(w?.totals?.editor_runs)} />
        </div>
        <SeriesChart data={(w?.series ?? []) as Point[]} series={[{ key: 'runs', label: 'editor runs', kind: 'bar' }]} height={130} />
        <div className="pm-two">
          <Rows rows={w?.by_team ?? []} cols={[{ key: 'team', label: 'team' }, { key: 'users', label: 'users', align: 'right' }, { key: 'saved', label: 'saved', align: 'right' }, { key: 'editor_runs', label: 'runs', align: 'right' }]} />
          <Rows rows={w?.by_user ?? []} cols={[{ key: 'user', label: 'user' }, { key: 'saved', label: 'saved', align: 'right' }, { key: 'shared', label: 'shared', align: 'right' }, { key: 'editor_runs', label: 'runs', align: 'right' }]} />
        </div>
      </MetricCard>

      <MetricCard m={j}>
        <div className="pm-stats">
          <Stat label="Job success" value={pct(j?.jobs?.totals?.success_rate)} hint={`${fmtInt(j?.jobs?.totals?.runs)} runs, ${fmtInt(j?.jobs?.totals?.retries)} retries`} />
          <Stat label="DAG success" value={pct(j?.dags?.totals?.success_rate)} hint={`${fmtInt(j?.dags?.totals?.runs)} runs`} />
          <Stat label="Mean time to recover" value={j?.recovery?.mttr_s == null ? '-' : `${fmtNumber(j.recovery.mttr_s / 60, { digits: 1 })} min`} hint={`${fmtInt(j?.recovery?.recovered)} of ${fmtInt(j?.recovery?.failures)} failures recovered`} />
        </div>
        <SeriesChart data={(j?.jobs?.series ?? []) as Point[]} series={[{ key: 'success_rate', label: 'job success rate', color: 'var(--success)' }]} yFormat={(n) => `${(n * 100).toFixed(0)}%`} height={140} />
        <Rows rows={j?.least_reliable ?? []} empty="No failing jobs" cols={[{ key: 'job', label: 'least reliable job' }, { key: 'team', label: 'team' }, { key: 'failed', label: 'failed', align: 'right' }, { key: 'runs', label: 'runs', align: 'right' }, { key: 'failure_rate', label: 'rate', align: 'right', render: (x: any) => pct(x.failure_rate, 0) }]} />
      </MetricCard>

      <MetricCard m={p}>
        <div className="pm-stats">
          <Stat label="Internal queries" value={fmtInt(p?.internal_total)} />
          <Stat label="Catalog objects crawled" value={fmtInt(p?.inventory?.objects)} hint={p?.inventory?.last_crawl ? `last ${String(p.inventory.last_crawl).replace('T', ' ').slice(0, 16)}` : undefined} />
          <Stat label="Event retention" value={`${p?.retention?.days ?? '-'} d`} hint={`${fmtInt(p?.retention?.events)} events kept`} />
        </div>
        <SeriesChart data={(p?.series ?? []) as Point[]} series={[{ key: 'queries', label: 'internal queries', kind: 'bar' }]} height={130} />
        <div className="pm-two">
          <BarList items={(p?.by_source ?? []).slice(0, 8).map((s: any) => ({ label: s.source, value: s.queries }))} />
          <Rows rows={p?.iceberg_maintenance ?? []} empty="No Iceberg maintenance runs" cols={[{ key: 'action', label: 'maintenance' }, { key: 'runs', label: 'runs', align: 'right' }]} />
        </div>
      </MetricCard>
    </div>
  );
}

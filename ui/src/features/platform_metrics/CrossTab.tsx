import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import { ErrorState, Spinner, fmtUsd } from '../../shell/components';
import { SeriesChart } from './Chart';
import { MetricCard, Rows, Stat } from './Card';
import { fmtInt, fmtSecs, pct } from './model';
import type { PlaneResponse, Point } from './types';

/* eslint-disable @typescript-eslint/no-explicit-any */
export default function CrossTab({ days }: { days: number }) {
  const [mins, setMins] = useState(30);
  const q = useQuery({ queryKey: ['platform_metrics', 'cross', days, mins], queryFn: () => api.get<PlaneResponse>('/platform_metrics/cross-plane', { days, retry_minutes: mins }) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const m = q.data?.metrics ?? {};
  const cost = m.cost_by_rg_hour, dr = m.denied_retries, ov = m.queue_vs_load;
  return (
    <div className="pm-grid">
      <MetricCard m={ov} wide>
        <SeriesChart
          height={260}
          seeded={ov?.seeded}
          data={(ov?.series ?? []) as Point[]}
          series={[
            { key: 'cpu_pct', label: 'cluster CPU %', kind: 'area', color: 'var(--info)' },
            { key: 'queue_p95_s', label: 'queue wait p95 (s)', axis: 'right', color: 'var(--warn)' },
            { key: 'failed', label: 'failed queries', kind: 'bar', axis: 'right', color: 'var(--danger)' },
          ]}
          yFormat={(n) => `${n.toFixed(0)}%`}
          yRightFormat={(n) => (n >= 1 ? n.toFixed(0) : n.toFixed(2))}
        />
        <p className="sk-muted pm-note">{ov?.hours_with_cluster_load} of {ov?.hours} hours have cluster load samples. {ov?.note}</p>
      </MetricCard>

      <MetricCard m={cost}>
        <div className="pm-stats">
          <Stat label="Total in window" value={fmtUsd(cost?.total_usd)} />
          {(cost?.totals ?? []).slice(0, 3).map((t: any) => (
            <Stat key={t.resource_group} label={t.resource_group} value={fmtUsd(t.cost_usd)} />
          ))}
        </div>
        <SeriesChart data={(cost?.series ?? []) as Point[]} series={(cost?.groups ?? []).map((g: string) => ({ key: g, kind: 'bar' as const, stack: 'c' }))} yFormat={fmtUsd} height={190} />
      </MetricCard>

      <MetricCard m={dr}>
        <div className="pm-toolbar">
          <label>
            Retry window{' '}
            <select value={mins} onChange={(e) => setMins(Number(e.target.value))} aria-label="retry window">
              {[5, 15, 30, 60, 240].map((n) => (
                <option key={n} value={n}>{n} minutes</option>
              ))}
            </select>
          </label>
        </div>
        <div className="pm-stats">
          <Stat label="Denied" value={fmtInt(dr?.denied)} hint={`${fmtInt(dr?.api_denied)} API`} />
          <Stat label="Users denied" value={fmtInt(dr?.users_denied)} />
          <Stat label="Users denied, then retried" value={fmtInt(dr?.users_retried)} hint={`${fmtInt(dr?.users_retried_ok)} then succeeded`} />
          <Stat label="Retried" value={fmtInt(dr?.retried)} hint={pct(dr?.retry_rate, 0)} />
          <Stat label="Retry succeeded" value={fmtInt(dr?.retried_ok)} />
          <Stat label="Median time to retry" value={fmtSecs(dr?.median_retry_s)} />
        </div>
        <Rows
          rows={dr?.rows ?? []}
          empty="No denied queries or API requests in this window"
          cols={[
            { key: 'ts', label: 'denied at', render: (x: any) => String(x.ts).replace('T', ' ').slice(0, 19) },
            { key: 'user', label: 'user' },
            { key: 'tables', label: 'table or endpoint', render: (x: any) => (x.tables ?? []).join(', ') || '-' },
            { key: 'retried', label: 'retried', render: (x: any) => (x.retried ? `yes, after ${fmtSecs(x.retry_after_s)}` : 'no') },
            { key: 'succeeded', label: 'then', render: (x: any) => (x.succeeded == null ? '-' : x.succeeded ? <span className="sk-badge" data-tone="success">succeeded</span> : <span className="sk-badge" data-tone="danger">failed again</span>) },
          ]}
        />
      </MetricCard>
    </div>
  );
}

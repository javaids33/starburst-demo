import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { ErrorState, Spinner, fmtNumber } from '../../shell/components';
import { SeriesChart } from './Chart';
import { MetricCard, Rows, Stat } from './Card';
import { WEEKDAYS, bytes, fmtInt, heatShade, pctNum } from './model';
import type { PlaneResponse, Point } from './types';

/* eslint-disable @typescript-eslint/no-explicit-any */
export default function CapacityTab({ days }: { days: number }) {
  const q = useQuery({ queryKey: ['platform_metrics', 'capacity', days], queryFn: () => api.get<PlaneResponse>('/platform_metrics/capacity', { days }) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const m = q.data?.metrics ?? {};
  const cpu = m.cpu_utilisation, ch = m.node_churn, hd = m.heap_headroom, lag = m.autoscale_lag, rg = m.rg_saturation, hm = m.concurrency_heatmap;
  const matrix: number[][] = hm?.matrix ?? [];
  const max = Math.max(0, ...matrix.flat());
  return (
    <div className="pm-grid">
      <MetricCard m={cpu}>
        <div className="pm-stats">
          <Stat label="Mean" value={pctNum(cpu?.mean_pct)} />
          <Stat label="Peak" value={pctNum(cpu?.peak_pct)} />
          <Stat label="Hours above 80%" value={fmtInt(cpu?.hours_above_80)} />
        </div>
        <SeriesChart data={(cpu?.series ?? []) as Point[]} series={[{ key: 'cpu_avg_pct', label: 'mean' }, { key: 'cpu_max_pct', label: 'peak', color: 'var(--warn)' }]} yFormat={(n) => `${n.toFixed(0)}%`} seeded={cpu?.seeded} />
      </MetricCard>

      <MetricCard m={ch}>
        <div className="pm-stats">
          <Stat label="Workers now" value={fmtInt(ch?.nodes_now)} />
          <Stat label="Joins" value={fmtInt(ch?.joins)} />
          <Stat label="Leaves" value={fmtInt(ch?.leaves)} />
        </div>
        <SeriesChart
          data={(ch?.series ?? []) as Point[]}
          series={[{ key: 'nodes_max', label: 'workers (max)' }, { key: 'nodes_min', label: 'workers (min)', color: 'var(--text-muted)' }, { key: 'node_joins', label: 'joins', kind: 'bar', axis: 'right', color: 'var(--success)' }, { key: 'node_leaves', label: 'leaves', kind: 'bar', axis: 'right', color: 'var(--danger)' }]}
          seeded={ch?.seeded}
        />
      </MetricCard>

      <MetricCard m={hd}>
        <div className="pm-stats">
          <Stat label="Peak heap used" value={pctNum(hd?.peak_heap_pct)} hint={`headroom ${pctNum(hd?.min_headroom_pct)}`} />
          <Stat label="Largest query peak" value={bytes(hd?.largest_query_peak_bytes)} />
        </div>
        <SeriesChart data={(hd?.series ?? []) as Point[]} series={[{ key: 'heap_pct', label: 'heap used (peak)' }, { key: 'query_peak_pct', label: 'largest query', color: 'var(--info)' }]} yFormat={(n) => `${n.toFixed(0)}%`} seeded={hd?.seeded} />
      </MetricCard>

      <MetricCard m={lag}>
        <div className="pm-stats">
          <Stat label="Episodes" value={fmtInt(lag?.episode_count)} />
          <Stat label="Mean lag" value={lag?.mean_lag_hours == null ? '-' : `${lag.mean_lag_hours} h`} />
          <Stat label="Hours with a queue" value={fmtInt(lag?.queued_hours)} hint={`queue >= ${lag?.threshold} (hourly mean)`} />
        </div>
        <SeriesChart data={(lag?.series ?? []) as Point[]} series={[{ key: 'queued_avg', label: 'queued queries', kind: 'area', color: 'var(--warn)' }, { key: 'nodes_max', label: 'workers', axis: 'right', color: 'var(--accent)' }]} seeded={lag?.seeded} />
        <Rows
          rows={lag?.episodes ?? []}
          empty="No queue formed while the node count stayed flat"
          cols={[
            { key: 'start', label: 'queue started', render: (x: any) => x.start.replace('T', ' ').slice(0, 16) },
            { key: 'hours', label: 'hours', align: 'right' },
            { key: 'peak_queued', label: 'peak queued', align: 'right' },
            { key: 'nodes_at_start', label: 'workers at start', align: 'right' },
            { key: 'lag_hours', label: 'scale-up lag', align: 'right', render: (x: any) => (x.lag_hours == null ? 'never scaled' : `${x.lag_hours} h`) },
            { key: 'simulated', label: '', render: (x: any) => (x.simulated ? <span className="sk-badge" data-tone="warn">seeded</span> : null) },
          ]}
        />
      </MetricCard>

      <MetricCard m={rg}>
        <SeriesChart data={(rg?.series ?? []) as Point[]} series={(rg?.series_keys ?? []).map((k: string) => ({ key: k }))} yFormat={(n) => `${n.toFixed(0)}%`} seeded={rg?.seeded} height={170} />
        <Rows
          rows={rg?.groups ?? []}
          cols={[
            { key: 'rg', label: 'group' },
            { key: 'running_peak', label: 'peak running', align: 'right', render: (x: any) => `${x.running_peak} / ${x.hard_concurrency_limit ?? '-'}` },
            { key: 'peak_saturation', label: 'saturation', align: 'right', render: (x: any) => (x.peak_saturation == null ? '-' : `${Math.round(x.peak_saturation * 100)}%`) },
            { key: 'saturated_hours', label: 'hours at limit', align: 'right' },
            { key: 'queued_peak', label: 'peak queued', align: 'right', render: (x: any) => `${x.queued_peak} / ${x.max_queued_limit ?? '-'}` },
            { key: 'queued_hours', label: 'hours queueing', align: 'right' },
          ]}
        />
      </MetricCard>

      <MetricCard m={hm} wide>
        <div className="pm-heat" role="grid" aria-label="running queries by weekday and hour">
          <span />
          {Array.from({ length: 24 }, (_, h) => (
            <span key={h} className="pm-heat-h">{h % 3 === 0 ? h : ''}</span>
          ))}
          {matrix.map((row, d) => (
            <div key={d} style={{ display: 'contents' }} role="row">
              <span className="pm-heat-d">{WEEKDAYS[d]}</span>
              {row.map((v, h) => (
                <div key={h} role="gridcell" className="pm-heat-cell" data-value={v} title={`${WEEKDAYS[d]} ${h}:00 - ${fmtNumber(v, { digits: 1 })} running`} style={{ background: heatShade(v, max) }} />
              ))}
            </div>
          ))}
        </div>
        <p className="sk-muted pm-note">
          Busiest slot: {WEEKDAYS[hm?.peak?.weekday ?? 0]} {hm?.peak?.hour ?? 0}:00 with {fmtNumber(hm?.peak?.running ?? 0, { digits: 1 })} running on average.
        </p>
      </MetricCard>
    </div>
  );
}

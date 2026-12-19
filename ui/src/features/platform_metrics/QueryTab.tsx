import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import { BarList, ErrorState, Spinner, fmtNumber } from '../../shell/components';
import { SeriesChart } from './Chart';
import { MetricCard, Rows, Stat } from './Card';
import { bytes, fmtBig, fmtInt, fmtSecs, pct, shortSql } from './model';
import type { PlaneResponse, Point } from './types';

/* eslint-disable @typescript-eslint/no-explicit-any */
export default function QueryTab({ days }: { days: number }) {
  const [dim, setDim] = useState<'user' | 'team' | 'group'>('user');
  const q = useQuery({ queryKey: ['platform_metrics', 'query', days, dim], queryFn: () => api.get<PlaneResponse>('/platform_metrics/query-plane', { days, dim }) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const m = q.data?.metrics ?? {};
  const f = m.failure_rate, w = m.queue_wait, p = m.plan_vs_exec, c = m.cost_by_dim, s = m.scan_efficiency, wf = m.write_footprint;
  const h = m.table_heat, v = m.view_usage, r = m.repeated_queries, a = m.client_adoption, mem = m.memory_pressure;
  return (
    <div className="pm-grid">
      <MetricCard m={f}>
        <div className="pm-stats">
          <Stat label="Failure rate" value={pct(f?.totals?.rate)} hint={`${fmtInt(f?.totals?.failed)} of ${fmtInt(f?.totals?.queries)} queries`} />
          <Stat label="User errors" value={fmtInt(f?.totals?.user_errors)} />
          <Stat label="System errors" value={fmtInt(f?.totals?.system_errors)} />
          <Stat label="Cancelled" value={fmtInt(f?.totals?.canceled)} />
        </div>
        <SeriesChart data={(f?.series ?? []) as Point[]} series={[{ key: 'rate', label: 'failure rate', color: 'var(--danger)' }]} yFormat={(n) => `${(n * 100).toFixed(0)}%`} height={170} />
        <BarList items={(f?.top_errors ?? []).map((e: any) => ({ label: e.error_code, value: e.n }))} />
      </MetricCard>

      <MetricCard m={w}>
        <div className="pm-stats">
          <Stat label="p50" value={fmtSecs(w?.overall?.p50)} />
          <Stat label="p95" value={fmtSecs(w?.overall?.p95)} />
          <Stat label="p99" value={fmtSecs(w?.overall?.p99)} hint={w?.resolution} />
        </div>
        <SeriesChart data={(w?.series ?? []) as Point[]} series={[{ key: 'p50' }, { key: 'p95' }, { key: 'p99' }]} yFormat={fmtSecs} height={170} />
      </MetricCard>

      <MetricCard m={p}>
        <div className="pm-stats">
          <Stat label="Planning" value={fmtSecs(p?.overall?.planning_s)} hint={`${pct(p?.overall?.planning_share)} of plan + run`} />
          <Stat label="Execution" value={fmtSecs(p?.overall?.execution_s)} />
          <Stat label="Queued" value={fmtSecs(p?.overall?.queued_s)} />
        </div>
        <SeriesChart data={(p?.series ?? []) as Point[]} series={[{ key: 'planning_s', label: 'analysis + planning', kind: 'bar', stack: 's' }, { key: 'execution_s', label: 'execution', kind: 'bar', stack: 's' }, { key: 'queued_s', label: 'queued', kind: 'bar', stack: 's' }]} yFormat={fmtSecs} height={170} />
      </MetricCard>

      <MetricCard m={c}>
        <div className="pm-toolbar" role="group" aria-label="cost grouping">
          {(['user', 'team', 'group'] as const).map((d) => (
            <button key={d} type="button" className="sk-btn" aria-pressed={dim === d} onClick={() => setDim(d)}>
              by {d}
            </button>
          ))}
        </div>
        <Rows
          rows={c?.rows ?? []}
          cols={[
            { key: 'key', label: dim },
            { key: 'queries', label: 'queries', align: 'right', render: (x: any) => fmtInt(x.queries) },
            { key: 'cpu_hours', label: 'CPU hours', align: 'right', render: (x: any) => fmtNumber(x.cpu_hours, { digits: 2 }) },
            { key: 'scan_bytes', label: 'scanned', align: 'right', render: (x: any) => bytes(x.scan_bytes) },
            { key: 'cpu_share', label: 'CPU share', align: 'right', render: (x: any) => pct(x.cpu_share) },
          ]}
        />
      </MetricCard>

      <MetricCard m={s}>
        <p className="sk-muted pm-note">Overall: {bytes(s?.overall_bytes_per_row_returned)} scanned per row returned.</p>
        <Rows
          rows={s?.by_user ?? []}
          cols={[
            { key: 'key', label: 'user' },
            { key: 'bytes_per_row_returned', label: 'bytes / row returned', align: 'right', render: (x: any) => bytes(x.bytes_per_row_returned) },
            { key: 'rows_scanned_per_row_returned', label: 'rows scanned / row returned', align: 'right', render: (x: any) => fmtBig(x.rows_scanned_per_row_returned) },
            { key: 'scan_bytes', label: 'scanned', align: 'right', render: (x: any) => bytes(x.scan_bytes) },
          ]}
        />
      </MetricCard>

      <MetricCard m={wf}>
        <p className="sk-muted pm-note">{bytes(wf?.total_written_bytes)} written in the window.</p>
        <div className="pm-two">
          <Rows rows={wf?.by_table ?? []} cols={[{ key: 'fqn', label: 'table' }, { key: 'written_bytes', label: 'bytes', align: 'right', render: (x: any) => bytes(x.written_bytes) }, { key: 'written_rows', label: 'rows', align: 'right', render: (x: any) => fmtBig(x.written_rows) }]} empty="No finished writes" />
          <Rows rows={wf?.by_team ?? []} cols={[{ key: 'team', label: 'team' }, { key: 'written_bytes', label: 'bytes', align: 'right', render: (x: any) => bytes(x.written_bytes) }, { key: 'writes', label: 'writes', align: 'right', render: (x: any) => fmtInt(x.writes) }]} empty="No finished writes" />
        </div>
      </MetricCard>

      <MetricCard m={h}>
        {h?.available === false ? (
          <div className="sk-empty pm-empty">{h.reason ?? 'Dataset heat is not available'}</div>
        ) : (
          <>
            <div className="pm-stats">
              {Object.entries(h?.counts ?? {}).map(([k, n]) => (
                <Stat key={k} label={k} value={fmtInt(n as number)} hint={bytes((h?.bytes ?? {})[k])} />
              ))}
            </div>
            <Rows rows={h?.dead ?? []} empty="No dormant tables" cols={[{ key: 'fqn', label: 'dead table' }, { key: 'storage_bytes', label: 'size', align: 'right', render: (x: any) => bytes(x.storage_bytes) }, { key: 'owner', label: 'owner' }]} />
            <p className="pm-note">
              <a href="/observability/heat">Open dataset heat</a> for the heat grid and safe cleanup.
            </p>
          </>
        )}
      </MetricCard>

      <MetricCard m={v}>
        {v?.available === false ? (
          <div className="sk-empty pm-empty">{v.reason}</div>
        ) : (
          <>
            <p className="sk-muted pm-note">{fmtInt(v?.total_views)} views in lineage.</p>
            <Rows rows={v?.views ?? []} cols={[{ key: 'view', label: 'view' }, { key: 'reads', label: 'reads', align: 'right', render: (x: any) => fmtInt(x.reads) }, { key: 'users', label: 'users', align: 'right' }, { key: 'base_tables', label: 'base tables', render: (x: any) => x.base_tables.join(', ') }]} />
          </>
        )}
      </MetricCard>

      <MetricCard m={r} wide>
        <Rows
          rows={r?.rows ?? []}
          empty={`No fingerprint ran ${r?.min_runs ?? 5} or more times`}
          cols={[
            { key: 'runs', label: 'runs', align: 'right', render: (x: any) => fmtInt(x.runs) },
            { key: 'saved_cpu_s', label: 'CPU saved (s)', align: 'right', render: (x: any) => fmtNumber(x.saved_cpu_s, { digits: 1 }) },
            { key: 'avg_cpu_s', label: 'avg CPU (s)', align: 'right', render: (x: any) => fmtNumber(x.avg_cpu_s, { digits: 2 }) },
            { key: 'n_users', label: 'users', align: 'right' },
            { key: 'recommendation', label: 'recommend', render: (x: any) => <span className="sk-badge" data-tone={x.recommendation === 'watch' ? 'muted' : 'info'}>{x.recommendation}</span> },
            { key: 'sample_sql', label: 'query', render: (x: any) => <code title={x.sample_sql}>{shortSql(x.sample_sql)}</code> },
          ]}
        />
      </MetricCard>

      <MetricCard m={a}>
        <div className="pm-two">
          <BarList items={(a?.tools ?? []).slice(0, 8).map((t: any) => ({ label: `${t.tool} (${t.users} users)`, value: t.queries }))} />
          <Rows rows={a?.drivers ?? []} cols={[{ key: 'driver', label: 'driver' }, { key: 'version', label: 'version' }, { key: 'queries', label: 'queries', align: 'right', render: (x: any) => fmtInt(x.queries) }, { key: 'users', label: 'users', align: 'right' }]} />
        </div>
        <SeriesChart data={(a?.trend ?? []) as Point[]} series={(a?.trend_tools ?? []).map((k: string) => ({ key: k, kind: 'bar' as const, stack: 't' }))} height={150} />
      </MetricCard>

      <MetricCard m={mem}>
        <div className="pm-stats">
          <Stat label="Largest query peak" value={bytes(mem?.peak_mem_bytes)} hint={mem?.heap_bytes ? `${pct(mem.peak_mem_bytes / mem.heap_bytes)} of ${bytes(mem.heap_bytes)} heap` : undefined} />
          <Stat label="Spill events" value={fmtInt(mem?.spill_events)} hint={bytes(mem?.spilled_bytes)} />
        </div>
        <SeriesChart data={(mem?.series ?? []) as Point[]} series={[{ key: 'peak_mem_bytes', label: 'peak query memory' }]} yFormat={bytes} height={150} />
        <Rows rows={mem?.top ?? []} empty="No large-memory or spilling queries" cols={[{ key: 'user', label: 'user' }, { key: 'peak_mem', label: 'peak', align: 'right', render: (x: any) => bytes(x.peak_mem) }, { key: 'spilled_bytes', label: 'spilled', align: 'right', render: (x: any) => bytes(x.spilled_bytes) }, { key: 'sql', label: 'query', render: (x: any) => <code>{shortSql(x.sql, 60)}</code> }]} />
      </MetricCard>
    </div>
  );
}

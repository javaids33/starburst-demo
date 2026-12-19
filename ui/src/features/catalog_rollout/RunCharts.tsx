import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { fmtDuration, fmtNumber } from '../../shell/components';
import { approxP95Breach, chartRows } from './model';
import type { RolloutCheck, RolloutPolicy } from './types';

export function RunCharts({ checks, policy }: { checks: RolloutCheck[]; policy: RolloutPolicy }) {
  const rows = chartRows(checks);
  const p95Line = approxP95Breach(checks, policy.max_p95_wall_ratio);
  const axisProps = { stroke: 'var(--text-muted)', tick: { fontSize: 11 } };
  const tip = { contentStyle: { background: 'var(--bg-elev)', border: '1px solid var(--border)', color: 'var(--text)' } };
  if (rows.length === 0) return <div className="sk-empty">No samples yet. Charts fill in as probes and watch checks run.</div>;
  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <figure aria-label="Error rate chart" style={{ margin: 0 }}>
        <figcaption>Error rate (threshold {policy.max_error_rate})</figcaption>
        <div style={{ width: '100%', height: 220 }}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={rows} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
              <XAxis dataKey="t" {...axisProps} />
              <YAxis {...axisProps} domain={[0, (max: number) => Math.max(max, policy.max_error_rate * 1.5, 0.01)]} tickFormatter={(n: number) => fmtNumber(n, { digits: 3 })} width={56} />
              <Tooltip {...tip} />
              <Legend />
              <ReferenceLine y={policy.max_error_rate} stroke="var(--danger)" strokeDasharray="6 4" label={{ value: 'max', fill: 'var(--danger)', fontSize: 11 }} />
              <Line type="monotone" dataKey="error_rate" name="error rate" stroke="var(--accent)" dot={false} connectNulls isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </figure>
      <figure aria-label="p95 wall chart" style={{ margin: 0 }}>
        <figcaption>
          p95 wall time
          {p95Line != null
            ? ` (breach line about ${policy.max_p95_wall_ratio}x the first watch sample; the true baseline is not exposed by the API)`
            : ' (no watch-phase p95 yet, so no breach line)'}
        </figcaption>
        <div style={{ width: '100%', height: 220 }}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={rows} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
              <XAxis dataKey="t" {...axisProps} />
              <YAxis {...axisProps} tickFormatter={(n: number) => fmtDuration(n)} width={56} />
              <Tooltip {...tip} formatter={(v: number) => fmtDuration(v)} />
              <Legend />
              {p95Line != null && (
                <ReferenceLine y={p95Line} stroke="var(--danger)" strokeDasharray="6 4" label={{ value: 'breach', fill: 'var(--danger)', fontSize: 11 }} />
              )}
              <Line type="monotone" dataKey="p95_wall_s" name="p95 wall" stroke="var(--info)" dot={false} connectNulls isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </figure>
    </div>
  );
}

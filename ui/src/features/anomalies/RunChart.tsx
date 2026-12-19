import { CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { fmtDuration } from '../../shell/components';
import type { RunPoint } from './types';

/** Wall time of the last runs of a fingerprint, baseline median as a line, the outlier as a red dot. */
export default function RunChart({ runs, outlierId, median }: { runs: RunPoint[]; outlierId: string; median: number | null }) {
  const data = runs.map((r, i) => ({ i: i + 1, wall: r.wall_s, query_id: r.query_id }));
  const out = data.find((d) => d.query_id === outlierId);
  return (
    <div style={{ width: '100%', height: 200 }} data-testid="run-chart">
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
          <XAxis dataKey="i" stroke="var(--text-muted)" tick={{ fontSize: 11 }} />
          <YAxis stroke="var(--text-muted)" tick={{ fontSize: 11 }} tickFormatter={(v: number) => fmtDuration(v)} width={56} />
          <Tooltip
            formatter={(v: number) => fmtDuration(v)}
            contentStyle={{ background: 'var(--bg-elev)', border: '1px solid var(--border)', color: 'var(--text)' }}
          />
          {median != null && <ReferenceLine y={median} stroke="var(--text-muted)" strokeDasharray="4 4" label={{ value: 'median', fontSize: 10, fill: 'var(--text-muted)' }} />}
          <Line type="monotone" dataKey="wall" name="wall" stroke="var(--accent)" dot={false} isAnimationActive={false} />
          {out && out.wall != null && <ReferenceDot x={out.i} y={out.wall} r={6} fill="var(--danger)" stroke="var(--danger)" />}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

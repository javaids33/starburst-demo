import { Area, Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { SEED_SUFFIX, hasSeeded, splitSeeded } from './model';
import type { Point } from './types';

const PALETTE = ['var(--accent)', 'var(--success)', 'var(--warn)', 'var(--danger)', 'var(--info)', 'var(--text-muted)'];

export interface Series {
  key: string;
  label?: string;
  kind?: 'line' | 'bar' | 'area';
  axis?: 'left' | 'right';
  color?: string;
  /** stack bars/areas with this id */
  stack?: string;
}

export interface SeriesChartProps {
  data: Point[];
  series: Series[];
  height?: number;
  yFormat?: (n: number) => string;
  yRightFormat?: (n: number) => string;
  /** the data carries `simulated` flags: draw those points dashed and say so */
  seeded?: boolean;
  testId?: string;
}

const tooltipStyle = { background: 'var(--bg-elev)', border: '1px solid var(--border)', color: 'var(--text)' };

/** One chart for every metric: lines, bars and areas on a left and right axis; seeded points are dashed. */
export function SeriesChart({ data, series, height = 220, yFormat, yRightFormat, seeded, testId }: SeriesChartProps) {
  const dashed = seeded ?? hasSeeded(data);
  const lineKeys = series.filter((s) => (s.kind ?? 'line') === 'line' || s.kind === 'area').map((s) => s.key);
  const rows = dashed ? splitSeeded(data, lineKeys) : data;
  const color = (s: Series, i: number) => s.color ?? PALETTE[i % PALETTE.length];
  const right = series.some((s) => s.axis === 'right');
  if (data.length === 0) return <div className="sk-empty pm-empty">No data in this window yet</div>;
  return (
    <div data-testid={testId ?? 'pm-chart'} data-seeded={dashed ? 'true' : 'false'} style={{ width: '100%', height }}>
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={rows} margin={{ top: 8, right: right ? 4 : 12, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
          <XAxis dataKey="t" stroke="var(--text-muted)" tick={{ fontSize: 11 }} minTickGap={32} />
          <YAxis yAxisId="left" stroke="var(--text-muted)" tick={{ fontSize: 11 }} tickFormatter={yFormat} width={52} />
          {right && <YAxis yAxisId="right" orientation="right" stroke="var(--text-muted)" tick={{ fontSize: 11 }} tickFormatter={yRightFormat} width={52} />}
          <Tooltip contentStyle={tooltipStyle} formatter={(v: unknown, name: unknown) => [typeof v === 'number' && yFormat ? yFormat(v) : String(v ?? '-'), String(name)]} />
          {series.length > 1 && <Legend />}
          {series.map((s, i) => {
            const axis = s.axis ?? 'left';
            const c = color(s, i);
            const kind = s.kind ?? 'line';
            if (kind === 'bar') return <Bar key={s.key} yAxisId={axis} dataKey={s.key} name={s.label ?? s.key} fill={c} stackId={s.stack} isAnimationActive={false} />;
            const live = kind === 'area' ? (
              <Area key={s.key} yAxisId={axis} dataKey={s.key} name={s.label ?? s.key} stroke={c} fill={c} fillOpacity={0.2} stackId={s.stack} connectNulls={false} isAnimationActive={false} />
            ) : (
              <Line key={s.key} yAxisId={axis} dataKey={s.key} name={s.label ?? s.key} stroke={c} dot={false} connectNulls={false} isAnimationActive={false} />
            );
            if (!dashed) return live;
            const seedKey = s.key + SEED_SUFFIX;
            const seed =
              kind === 'area' ? (
                <Area key={seedKey} yAxisId={axis} dataKey={seedKey} name={`${s.label ?? s.key} (seeded history)`} stroke={c} fill={c} fillOpacity={0.08} strokeDasharray="4 3" stackId={s.stack} connectNulls={false} isAnimationActive={false} legendType="none" />
              ) : (
                <Line key={seedKey} yAxisId={axis} dataKey={seedKey} name={`${s.label ?? s.key} (seeded history)`} stroke={c} strokeDasharray="4 3" dot={false} connectNulls={false} isAnimationActive={false} legendType="none" />
              );
            return [seed, live];
          })}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

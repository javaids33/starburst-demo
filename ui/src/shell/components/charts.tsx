import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { statusTone } from './basic';
import { fmtNumber } from './format';

const PALETTE = ['var(--accent)', 'var(--success)', 'var(--warn)', 'var(--danger)', 'var(--info)', 'var(--text-muted)'];

export interface ChartSeries {
  key: string;
  label?: string;
  color?: string;
}
export interface TimeSeriesChartProps {
  /** one object per x value */
  data: Record<string, unknown>[];
  series: ChartSeries[];
  /** key in `data` for the x axis */
  x: string;
  kind?: 'line' | 'area' | 'bar';
  stacked?: boolean;
  height?: number;
  /** fixed pixel width (default: fill the container) */
  width?: number;
  yFormat?: (n: number) => string;
}

export function TimeSeriesChart({ data, series, x, kind = 'line', stacked, height = 240, width, yFormat = (n) => fmtNumber(n, { compact: true }) }: TimeSeriesChartProps) {
  const color = (s: ChartSeries, i: number) => s.color ?? PALETTE[i % PALETTE.length];
  const common = { data, margin: { top: 8, right: 12, bottom: 0, left: 0 } };
  const axes = [
    <CartesianGrid key="g" stroke="var(--border)" strokeDasharray="3 3" />,
    <XAxis key="x" dataKey={x} stroke="var(--text-muted)" tick={{ fontSize: 11 }} />,
    <YAxis key="y" stroke="var(--text-muted)" tick={{ fontSize: 11 }} tickFormatter={yFormat} width={48} />,
    <Tooltip key="t" contentStyle={{ background: 'var(--bg-elev)', border: '1px solid var(--border)', color: 'var(--text)' }} />,
    series.length > 1 ? <Legend key="l" /> : null,
  ];
  const stack = stacked ? 'a' : undefined;
  let chart;
  if (kind === 'bar')
    chart = (
      <BarChart {...common} width={width} height={height}>
        {axes}
        {series.map((s, i) => (
          <Bar key={s.key} dataKey={s.key} name={s.label ?? s.key} fill={color(s, i)} stackId={stack} isAnimationActive={false} />
        ))}
      </BarChart>
    );
  else if (kind === 'area')
    chart = (
      <AreaChart {...common} width={width} height={height}>
        {axes}
        {series.map((s, i) => (
          <Area key={s.key} dataKey={s.key} name={s.label ?? s.key} stroke={color(s, i)} fill={color(s, i)} fillOpacity={0.25} stackId={stack} isAnimationActive={false} />
        ))}
      </AreaChart>
    );
  else
    chart = (
      <LineChart {...common} width={width} height={height}>
        {axes}
        {series.map((s, i) => (
          <Line key={s.key} dataKey={s.key} name={s.label ?? s.key} stroke={color(s, i)} dot={false} isAnimationActive={false} />
        ))}
      </LineChart>
    );
  return (
    <div data-testid="timeseries" data-kind={kind} style={{ width: width ?? '100%', height }}>
      {width ? chart : <ResponsiveContainer width="100%" height="100%">{chart}</ResponsiveContainer>}
    </div>
  );
}

export function BarList({ items, format = (n) => fmtNumber(n) }: { items: { label: string; value: number; href?: string }[]; format?: (n: number) => string }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return (
    <div className="sk-barlist">
      {items.map((it) => (
        <div className="sk-barlist-row" key={it.label}>
          {it.href ? <a href={it.href}>{it.label}</a> : <span title={it.label}>{it.label}</span>}
          <div className="sk-barlist-track">
            <div className="sk-barlist-fill" role="presentation" style={{ width: `${(it.value / max) * 100}%` }} />
          </div>
          <span className="sk-mono">{format(it.value)}</span>
        </div>
      ))}
    </div>
  );
}

export function Sparkline({ values, width = 100, height = 24, area }: { values: number[]; width?: number; height?: number; area?: boolean }) {
  if (values.length === 0) return <svg width={width} height={height} role="img" aria-label="no data" />;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const step = values.length > 1 ? (width - 2) / (values.length - 1) : 0;
  const pts = values.map((v, i) => `${(1 + i * step).toFixed(1)},${(height - 2 - ((v - min) / span) * (height - 4)).toFixed(1)}`);
  return (
    <svg width={width} height={height} role="img" aria-label="sparkline">
      {area && <polygon points={`1,${height - 1} ${pts.join(' ')} ${(1 + (values.length - 1) * step).toFixed(1)},${height - 1}`} fill="var(--accent)" opacity={0.2} />}
      <polyline points={pts.join(' ')} fill="none" stroke="var(--accent)" strokeWidth={1.5} />
    </svg>
  );
}

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/** matrix[day][hour], 7 rows x 24 columns. */
export function Heatmap({ matrix, rowLabels = DAYS, format = (n) => fmtNumber(n) }: { matrix: number[][]; rowLabels?: string[]; format?: (n: number) => string }) {
  const max = Math.max(1, ...matrix.flat());
  return (
    <div className="sk-heatmap" role="grid" aria-label="heatmap">
      <span />
      {Array.from({ length: 24 }, (_, h) => (
        <span key={h} style={{ textAlign: 'center' }}>
          {h % 3 === 0 ? h : ''}
        </span>
      ))}
      {matrix.map((row, d) => (
        <div key={d} style={{ display: 'contents' }} role="row">
          <span>{rowLabels[d] ?? d}</span>
          {Array.from({ length: 24 }, (_, h) => {
            const v = row[h] ?? 0;
            return (
              <div
                key={h}
                className="sk-heatmap-cell"
                role="gridcell"
                title={`${rowLabels[d] ?? d} ${h}:00 - ${format(v)}`}
                data-value={v}
                style={v > 0 ? { background: `color-mix(in srgb, var(--accent) ${Math.round(15 + (v / max) * 85)}%, transparent)` } : undefined}
              />
            );
          })}
        </div>
      ))}
    </div>
  );
}

export interface GanttItem {
  id: string;
  label: string;
  start: Date | string | number;
  end?: Date | string | number | null;
  state?: string;
}
const ms = (v: Date | string | number) => (v instanceof Date ? v.getTime() : typeof v === 'number' ? v : Date.parse(v));

export function Gantt({ items }: { items: GanttItem[] }) {
  if (items.length === 0) return <div className="sk-empty">No items</div>;
  const now = Date.now();
  const spans = items.map((i) => ({ i, s: ms(i.start), e: i.end != null ? ms(i.end) : now }));
  const min = Math.min(...spans.map((x) => x.s));
  const max = Math.max(...spans.map((x) => x.e));
  const total = Math.max(1, max - min);
  return (
    <div className="sk-gantt" role="list">
      {spans.map(({ i, s, e }) => (
        <div className="sk-gantt-row" key={i.id} role="listitem">
          <span title={i.label} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {i.label}
          </span>
          <div className="sk-gantt-lane">
            <div
              className="sk-gantt-bar"
              data-tone={statusTone(i.state)}
              data-testid={`gantt-bar-${i.id}`}
              title={`${i.label}: ${((e - s) / 1000).toFixed(1)}s`}
              style={{ left: `${((s - min) / total) * 100}%`, width: `${((e - s) / total) * 100}%` }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

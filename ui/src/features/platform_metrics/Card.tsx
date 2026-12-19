import type { ReactNode } from 'react';
import type { MetricInfo } from './types';

/** A metric panel: title, one-line definition, the chart or table, and its data source. */
export function MetricCard({ m, children, wide }: { m: MetricInfo | undefined; children?: ReactNode; wide?: boolean }) {
  if (!m) return null;
  return (
    <section className={`pm-card${wide ? ' pm-wide' : ''}`} data-metric={m.id} aria-label={m.title}>
      <header className="pm-card-head">
        <h3>{m.title}</h3>
        {m.seeded && (
          <span className="sk-badge pm-seeded" data-tone="warn" title={m.note ?? 'includes seeded history (simulated)'}>
            seeded history
          </span>
        )}
      </header>
      <p className="pm-def">{m.definition}</p>
      {m.error ? <div className="pm-error" role="alert">This metric could not be computed: {m.error}</div> : children}
      <footer className="pm-source">
        Source: {m.source}
        {m.seeded && m.seeded_hours != null && ` | ${m.seeded_hours} seeded hour(s), ${m.live_hours ?? 0} live`}
      </footer>
    </section>
  );
}

export interface Col<R> {
  key: string;
  label: string;
  render?: (r: R) => ReactNode;
  align?: 'right';
}

/** A small, dense, static table (rows are already ranked and capped by the API). */
export function Rows<R extends object>({ rows, cols, empty = 'Nothing in this window' }: { rows: R[]; cols: Col<R>[]; empty?: string }) {
  if (rows.length === 0) return <div className="sk-empty pm-empty">{empty}</div>;
  return (
    <div className="pm-table-wrap">
      <table className="pm-table">
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c.key} style={c.align ? { textAlign: c.align } : undefined}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {cols.map((c) => (
                <td key={c.key} style={c.align ? { textAlign: c.align } : undefined}>
                  {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? '-')}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="pm-stat">
      <div className="sk-tile-label">{label}</div>
      <div className="pm-stat-value">{value}</div>
      {hint && <div className="sk-muted pm-stat-hint">{hint}</div>}
    </div>
  );
}

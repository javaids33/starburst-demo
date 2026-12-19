import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { BarList, ErrorState, Spinner, fmtBytes, fmtNumber } from '../../shell/components';
import { RATING_COLOR, hotShare, pct } from './model';
import { Legend } from './shared';
import { RATINGS, type Overview as OverviewData, type Rating } from './types';

export default function Overview({ onPick, onOpen }: { onPick: (rating: Rating | null, schema?: string) => void; onOpen: (fqn: string) => void }) {
  const q = useQuery({ queryKey: ['dataset_heat', 'overview'], queryFn: () => api.get<OverviewData>('/dataset_heat/overview') });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const o = q.data;
  if (!o) return null;
  const idleBytes = o.bytes.cold + o.bytes.dormant;
  return (
    <div>
      {o.history_days < o.thresholds.cold_days && (
        <div className="dh-warn" role="status">
          Usage history covers {Math.round(o.history_days)} days, less than the {o.thresholds.cold_days}-day cold window. Objects never read are rated cold (*), not dormant, until the history is long enough.
        </div>
      )}
      <div className="dh-tiles">
        {RATINGS.map((r) => (
          <button key={r} type="button" className="sk-tile dh-tile" onClick={() => onPick(r)} style={{ borderLeft: `4px solid ${RATING_COLOR[r]}` }}>
            <div className="sk-tile-label">{r}</div>
            <div className="sk-tile-value">{fmtNumber(o.counts[r])}</div>
            <div className="sk-muted" style={{ fontSize: 12 }}>
              {fmtBytes(o.bytes[r])} ({fmtNumber(Math.round(pct(o.counts[r], o.total)))}%)
            </div>
          </button>
        ))}
      </div>
      <p className="sk-muted" style={{ marginTop: 0 }}>
        {fmtNumber(o.total)} objects, {fmtBytes(o.total_bytes)} stored. {fmtBytes(idleBytes)} ({fmtNumber(Math.round(pct(idleBytes, o.total_bytes)))}%) sits in cold or dormant objects.
        Kinds: {Object.entries(o.kinds).map(([k, n]) => `${n} ${k}`).join(', ')}. Origins: {Object.entries(o.origins).map(([k, n]) => `${n} ${k}`).join(', ')}.
      </p>
      <Legend thresholds={o.thresholds} />
      <h3>Heat grid by schema</h3>
      <p className="sk-muted" style={{ marginTop: 0 }}>One square per table, view or MV; hottest first. Click a square for details, a schema name to list it.</p>
      <div className="dh-grid">
        {o.by_schema.map((s) => (
          <div className="dh-schema" key={`${s.catalog}.${s.schema}`}>
            <div className="dh-schema-name">
              <a href="#datasets" onClick={(e) => { e.preventDefault(); onPick(null, s.schema); }}>{s.catalog}.{s.schema}</a>
              <div className="sk-muted" style={{ fontSize: 11 }}>
                {s.total} objects, {fmtBytes(s.bytes)}, {Math.round(hotShare(s.counts))}% hot/warm
              </div>
              <div className="dh-bar" aria-hidden="true">
                {RATINGS.map((r) => (
                  <span key={r} style={{ width: `${pct(s.counts[r], s.total)}%`, background: RATING_COLOR[r] }} />
                ))}
              </div>
            </div>
            <div className="dh-cells">
              {s.cells.map((c) => (
                <button
                  key={c.fqn}
                  type="button"
                  className="dh-cell"
                  data-rating={c.rating}
                  title={`${c.fqn}: ${c.rating}, ${c.reads_30d} reads (30d)`}
                  aria-label={`${c.fqn} ${c.rating}`}
                  style={{ background: RATING_COLOR[c.rating] }}
                  onClick={() => onOpen(c.fqn)}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
      {o.top_hot.length > 0 && (
        <>
          <h3>Hottest (reads in 7 days)</h3>
          <BarList items={o.top_hot.map((t) => ({ label: t.fqn, value: t.reads_7d }))} />
        </>
      )}
      <p className="sk-muted" style={{ fontSize: 11 }}>
        Sources: {Object.entries(o.sources).map(([k, v]) => `${k} ${v ? 'ok' : 'not installed'}`).join(', ')}
      </p>
    </div>
  );
}

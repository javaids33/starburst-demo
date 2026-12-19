import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  Spinner,
  StatTile,
  fmtBytes,
  fmtDuration,
  fmtNumber,
  type Column,
} from '../../shell/components';
import { BASE_KEY } from './keys';
import {
  DEFAULT_DIRECT_WINDOW,
  DIRECT_WINDOWS,
  type DirectCatalog,
  type DirectOverview,
  type HeavyQuery,
  type PushdownStatus,
  pushdownText,
  pushdownTone,
  sharePct,
  unpushedLine,
  windowLabel,
} from './direct_model';

const REFRESH_MS = 60_000;

function PushBadge({ status }: { status: PushdownStatus | null | undefined }) {
  return (
    <span className="sk-badge" data-tone={pushdownTone(status)} data-pushdown={status ?? 'none'}>
      {pushdownText(status)}
    </span>
  );
}

const HEAVY_COLUMNS: Column<HeavyQuery>[] = [
  {
    key: 'pushdown_label',
    label: 'Pushdown',
    width: 170,
    render: (_v, r) => <PushBadge status={r.pushdown?.status} />,
  },
  { key: 'rows', label: 'Rows pulled', type: 'number', width: 110 },
  { key: 'bytes', label: 'Bytes', type: 'bytes', width: 90 },
  { key: 'team', label: 'Team', width: 120 },
  { key: 'tool', label: 'Tool', width: 120 },
  { key: 'user', label: 'User', width: 110 },
  { key: 'repeats', label: 'Runs', type: 'number', width: 60 },
  { key: 'wall_s', label: 'Wall', type: 'duration', width: 80, render: (v) => (v == null ? '—' : fmtDuration(Number(v))) },
  { key: 'sql', label: 'SQL', width: 520, render: (v) => <code className="ch-sql">{String(v).replace(/\s+/g, ' ')}</code> },
];

function LoadBars({ title, rows, labelKey, total }: {
  title: string;
  rows: { label: string; queries: number; rows: number; bytes: number }[];
  labelKey: string;
  total: number;
}) {
  return (
    <section className="ch-load" aria-label={title}>
      <h4>{title}</h4>
      {rows.length === 0 && <div className="ch-muted">no traffic</div>}
      <ul>
        {rows.slice(0, 8).map((r) => (
          <li key={r.label} data-key={`${labelKey}:${r.label}`}>
            <span className="ch-load-name" title={r.label}>{r.label}</span>
            <span className="ch-load-bar" aria-hidden="true">
              <span style={{ width: `${Math.max(2, sharePct(r.rows, total))}%` }} />
            </span>
            <span className="ch-load-num">
              {fmtNumber(r.rows, { compact: true })} rows · {fmtNumber(r.queries)} q · {sharePct(r.rows, total)}%
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function QueryDetail({ q }: { q: HeavyQuery }) {
  const p = q.pushdown;
  return (
    <div className="ch-detail" data-testid="direct-query-detail">
      <div>
        <strong>{pushdownText(p?.status)}</strong>
        {q.repeats > 1 && <span className="ch-muted"> · same shape ran {q.repeats} times, {fmtNumber(q.shape_rows)} rows in total</span>}
        {p?.error && <span className="ch-error"> · {p.error}</span>}
      </div>
      {p && p.scans.length > 0 && (
        <table className="ch-scans">
          <thead>
            <tr>
              <th>Source table</th><th>Filter</th><th>Aggregation</th><th>Limit</th><th>Join</th>
            </tr>
          </thead>
          <tbody>
            {p.scans.map((s, i) => (
              <tr key={i}>
                <td title={s.table}>{s.table.slice(0, 60)}</td>
                <td data-v={s.filter}>{s.filter === 'none' ? 'no predicate' : s.filter === 'residual' ? 'in Trino' : s.filter}</td>
                <td data-v={s.aggregation}>{s.aggregation === 'residual' ? 'in Trino' : s.aggregation}</td>
                <td data-v={s.limit}>{s.limit === 'residual' ? 'in Trino' : s.limit}</td>
                <td data-v={String(s.join_in_trino)}>{s.join_in_trino ? 'in Trino' : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <pre className="ch-sql-full">{q.sql}</pre>
    </div>
  );
}

function CatalogSection({ c }: { c: DirectCatalog }) {
  const [selected, setSelected] = useState<string | null>(null);
  const sel = c.heaviest.find((h) => h.query_id === selected) ?? null;
  const s = c.pushdown_summary;
  return (
    <article className="ch-direct" data-direct-catalog={c.catalog}>
      <header className="ch-card-head">
        <h3 className="ch-name">{c.catalog}</h3>
        <span className="sk-badge" data-tone="muted">{c.connector}</span>
      </header>

      <div className="ch-tiles">
        <StatTile label="Queries" value={fmtNumber(c.queries)} />
        <StatTile label="Rows pulled" value={fmtNumber(c.rows, { compact: true })} />
        <StatTile label="Bytes pulled" value={fmtBytes(c.bytes)} />
        <StatTile label="Not pushed down" value={unpushedLine(s)} />
      </div>

      <section className="ch-suggest" aria-label={`Protect ${c.catalog}`}>
        <h4>Protect the source</h4>
        <ul>
          {c.suggestions.map((x) => (
            <li key={x.kind} data-kind={x.kind}>{x.text}</li>
          ))}
        </ul>
      </section>

      <div className="ch-loads">
        <LoadBars
          title="Load by team"
          labelKey="team"
          total={c.rows}
          rows={c.teams.map((t) => ({ label: t.team, queries: t.queries, rows: t.rows, bytes: t.bytes }))}
        />
        <LoadBars
          title="Load by client tool"
          labelKey="tool"
          total={c.rows}
          rows={c.tools.map((t) => ({ label: t.tool, queries: t.queries, rows: t.rows, bytes: t.bytes }))}
        />
      </div>

      <h4>Heaviest federated queries</h4>
      {c.heaviest.length === 0 ? (
        <div className="ch-muted">No data queries in this window.</div>
      ) : (
        <DataTable
          columns={HEAVY_COLUMNS}
          rows={c.heaviest}
          onRowClick={(r) => setSelected(r.query_id === selected ? null : r.query_id)}
          csvName={`${c.catalog}-heaviest`}
          height={Math.min(320, 44 + c.heaviest.length * 32)}
        />
      )}
      {sel && <QueryDetail q={sel} />}
    </article>
  );
}

export function DirectPane() {
  const [minutes, setMinutes] = useState<number>(DEFAULT_DIRECT_WINDOW);
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: [...BASE_KEY, 'direct', minutes],
    queryFn: () => api.get<DirectOverview>('/connector_health/direct', { minutes, top: 5 }),
    refetchInterval: REFRESH_MS,
  });
  return (
    <div className="ch-direct-pane">
      <div className="ch-direct-bar">
        <p className="ch-muted">
          JDBC catalogs reach their source database directly. Rows and bytes are what Trino pulled from the source;
          pushdown comes from EXPLAIN of the heaviest queries.
        </p>
        <label className="ch-window">
          window
          <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} aria-label="direct window">
            {DIRECT_WINDOWS.map((m) => (
              <option key={m} value={m}>{windowLabel(m)}</option>
            ))}
          </select>
        </label>
      </div>
      {q.isLoading && <Spinner label="Analysing direct connections" />}
      {q.error && <ErrorState error={q.error} onRetry={() => void qc.invalidateQueries({ queryKey: BASE_KEY })} />}
      {q.data && q.data.items.length === 0 && (
        <EmptyState title="No direct (JDBC) catalogs" description="Catalogs on postgresql, mysql, sqlserver, oracle and similar connectors appear here." />
      )}
      {q.data?.items.map((c) => <CatalogSection key={c.catalog} c={c} />)}
    </div>
  );
}

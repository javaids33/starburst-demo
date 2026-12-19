import { useState, type ReactNode } from 'react';
import { Link, Route, Routes, useNavigate, useParams } from 'react-router-dom';
import { useFeatureInstalled } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  Heatmap,
  PageHeader,
  Sparkline,
  Spinner,
  StatTile,
  TimeSeriesChart,
  fmtBytes,
  fmtDuration,
  fmtNumber,
  fmtUsd,
} from '../../shell/components';
import type { Column, Row } from '../../shell/components';
import { checkLink, editorLink, useMyRecurring, useProfile, useUsers, type Recurring } from './api';

const asRows = (x: unknown) => x as Row[];

function Async({ q, children }: { q: { isLoading: boolean; error: unknown; refetch: () => unknown }; children: ReactNode }) {
  if (q.isLoading) return <Spinner label="Loading" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return <>{children}</>;
}

function Windows({ days, onChange }: { days: number; onChange: (d: number) => void }) {
  return (
    <label>
      Window{' '}
      <select value={days} onChange={(e) => onChange(Number(e.target.value))} aria-label="Window">
        {[7, 14, 30, 90].map((d) => (
          <option key={d} value={d}>
            {d} days
          </option>
        ))}
      </select>
    </label>
  );
}

function UsersList() {
  const [days, setDays] = useState(30);
  const [q, setQ] = useState('');
  const [wl, setWl] = useState('');
  const nav = useNavigate();
  const res = useUsers(days, q);
  const profileLink = (u: unknown) => `/insights/users/${encodeURIComponent(String(u))}`;
  const badge = (v: unknown, row: Row) =>
    v ? (
      <Link className="sk-badge" to={profileLink(row.user)} onClick={(e) => e.stopPropagation()}>
        {String(v)}
      </Link>
    ) : (
      ''
    );
  const all = res.data?.items ?? [];
  const wlTypes = Array.from(new Set(all.map((u) => u.workload_type ?? 'unclassified'))).sort();
  const items = wl ? all.filter((u) => (u.workload_type ?? 'unclassified') === wl) : all;
  const cols: Column[] = [
    { key: 'user', label: 'User', render: (v) => <Link to={profileLink(v)} onClick={(e) => e.stopPropagation()}>{String(v)}</Link> },
    { key: 'workload_type', label: 'Workload', width: 110, render: badge },
    { key: 'queries', label: 'Queries', type: 'number', width: 90 },
    { key: 'cpu_s', label: 'CPU', type: 'duration', width: 90 },
    { key: 'wall_s', label: 'Wall', type: 'duration', width: 90 },
    { key: 'scan_bytes', label: 'Scanned', type: 'bytes', width: 100 },
    { key: 'failure_rate', label: 'Failure rate', width: 100, render: (v) => `${(Number(v) * 100).toFixed(1)}%` },
    { key: 'top_source', label: 'Top source', width: 130, render: badge },
    { key: 'last_seen', label: 'Last seen', type: 'time', width: 120 },
  ];
  return (
    <div className="sk-stack">
      <PageHeader title="Users" subtitle="Per-user workload profile" actions={<Link to="/insights/users/mine">My queries</Link>} />
      <div className="sk-toolbar">
        <input placeholder="Filter users" aria-label="Filter users" value={q} onChange={(e) => setQ(e.target.value)} />
        <label>
          Workload{' '}
          <select value={wl} onChange={(e) => setWl(e.target.value)} aria-label="Workload type">
            <option value="">All</option>
            {wlTypes.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <Windows days={days} onChange={setDays} />
      </div>
      <Async q={res}>
        <DataTable columns={cols} rows={asRows(items)} csvName="users" emptyText="No users in this window"
          onRowClick={(r) => nav(`/insights/users/${encodeURIComponent(String(r.user))}`)} />
      </Async>
    </div>
  );
}

function UserProfilePage() {
  const { user = '' } = useParams();
  const [days, setDays] = useState(30);
  const res = useProfile(user, days);
  const p = res.data;
  return (
    <div className="sk-stack">
      <PageHeader title={user} subtitle={<Link to="/insights/users">All users</Link>} actions={<Windows days={days} onChange={setDays} />} />
      <Async q={res}>
        {p && (
          <>
            <div className="sk-tiles">
              <StatTile label="Queries" value={fmtNumber(p.totals.queries)} />
              <StatTile label="CPU" value={fmtDuration(p.totals.cpu_s)} />
              <StatTile label="Scanned" value={fmtBytes(p.totals.scan_bytes)} />
              <StatTile label="Failure rate" value={`${(p.totals.failure_rate * 100).toFixed(1)}%`} />
              <StatTile label="p95 queued" value={fmtDuration(p.p95_queued_s)} />
              <StatTile label="p95 peak memory" value={fmtBytes(p.p95_peak_memory_bytes)} />
              {p.cost_usd != null && <StatTile label="Cost" value={fmtUsd(p.cost_usd)} />}
            </div>
            <h4>Queries per day</h4>
            <TimeSeriesChart data={p.daily} x="day" kind="bar" series={[{ key: 'queries', label: 'Queries' }, { key: 'failed', label: 'Failed' }]} />
            <h4>Activity by weekday and hour (UTC)</h4>
            <Heatmap matrix={p.heatmap} />
            {p.workload_mix && p.workload_mix.length > 0 && (
              <p>Workload mix: {p.workload_mix.map((m) => `${m.workload_type} ${m.queries}`).join(', ')}</p>
            )}
            <h4>Top query shapes</h4>
            <DataTable
              csvName={false}
              columns={[
                { key: 'sample_sql', label: 'Sample SQL' },
                { key: 'count', label: 'Runs', type: 'number', width: 70 },
                { key: 'p50_wall_s', label: 'p50 wall', type: 'duration', width: 90 },
                { key: 'p95_wall_s', label: 'p95 wall', type: 'duration', width: 90 },
                { key: 'cpu_s', label: 'CPU', type: 'duration', width: 90 },
              ]}
              rows={asRows(p.top_fingerprints)}
            />
            <div className="sk-row-2">
              <div>
                <h4>Top tables</h4>
                <DataTable csvName={false} columns={[{ key: 'fqn', label: 'Table' }, { key: 'queries', label: 'Queries', type: 'number', width: 80 }]} rows={asRows(p.top_tables)} />
              </div>
              <div>
                <h4>Top errors</h4>
                <DataTable csvName={false} emptyText="No failures"
                  columns={[{ key: 'error_code', label: 'Error', width: 160 }, { key: 'count', label: 'Count', type: 'number', width: 70 }, { key: 'sample_message', label: 'Sample' }]}
                  rows={asRows(p.top_errors)} />
              </div>
            </div>
            <h4>Sources</h4>
            <DataTable csvName={false} columns={[{ key: 'source', label: 'Source' }, { key: 'queries', label: 'Queries', type: 'number', width: 80 }]} rows={asRows(p.sources)} />
          </>
        )}
      </Async>
    </div>
  );
}

export function MyQueries() {
  const [days, setDays] = useState(30);
  const res = useMyRecurring(days);
  const canCheck = useFeatureInstalled('profile_to_check');
  const nav = useNavigate();
  const cols: Column[] = [
    { key: 'sample_sql', label: 'Query', render: (v) => <code title={String(v)}>{String(v).slice(0, 120)}</code> },
    { key: 'runs', label: 'Runs', type: 'number', width: 70 },
    { key: 'series', label: 'Trend', width: 120, render: (v) => <Sparkline values={v as number[]} width={100} /> },
    { key: 'daily', label: 'Daily', width: 80, render: (v) => (v ? 'daily' : '') },
    { key: 'median_hour', label: 'Usual hour', width: 90, render: (v) => `${String(v).padStart(2, '0')}:00` },
    { key: 'avg_wall_s', label: 'Avg wall', type: 'duration', width: 90 },
    { key: 'cpu_s_total', label: 'CPU total', type: 'duration', width: 90 },
    { key: 'last_run', label: 'Last run', type: 'time', width: 120 },
    {
      key: 'fingerprint',
      label: 'Actions',
      width: 220,
      render: (_v, row) => {
        const r = row as unknown as Recurring;
        return (
          <span className="sk-actions">
            <button type="button" className="sk-btn" onClick={() => nav(editorLink(r.sample_sql))}>
              Open in editor
            </button>
            {canCheck && (
              <Link className="sk-btn" to={checkLink(r.fingerprint)}>
                Schedule check
              </Link>
            )}
          </span>
        );
      },
    },
  ];
  const items = res.data?.items ?? [];
  return (
    <div className="sk-stack">
      <PageHeader title="My queries" subtitle="Queries you run repeatedly" actions={<Windows days={days} onChange={setDays} />} />
      <Async q={res}>
        {items.length === 0 ? (
          <EmptyState title="No recurring queries" description="Queries you run at least twice in the window show up here." />
        ) : (
          <DataTable columns={cols} rows={asRows(items)} csvName="my-queries" />
        )}
      </Async>
    </div>
  );
}

export default function Page() {
  return (
    <Routes>
      <Route index element={<UsersList />} />
      <Route path="mine" element={<MyQueries />} />
      <Route path=":user" element={<UserProfilePage />} />
    </Routes>
  );
}

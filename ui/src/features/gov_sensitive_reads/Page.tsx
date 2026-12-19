import { useMemo, useState, type ReactNode } from 'react';
import { useFeatureInstalled } from '../../shell/api';
import {
  BarList,
  DataTable,
  ErrorState,
  PageHeader,
  Spinner,
  StatTile,
  Tabs,
  TimeSeriesChart,
  fmtNumber,
} from '../../shell/components';
import type { Column, Row } from '../../shell/components';
import { useAuthMode, useOpenFlags, useReads, useSummary, type Filters, type SummaryItem } from './api';

const asRows = (x: unknown) => x as Row[];

function Async({ q, children }: { q: { isLoading: boolean; error: unknown; refetch: () => unknown }; children: ReactNode }) {
  if (q.isLoading) return <Spinner label="Loading" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return <>{children}</>;
}

function Badge({ children, tone }: { children: ReactNode; tone: 'danger' | 'warn' }) {
  return (
    <span className="sk-badge" style={{ color: `var(--${tone})`, border: `1px solid var(--${tone})`, borderRadius: 4, padding: '0 6px' }}>
      {children}
    </span>
  );
}

function Empty() {
  return (
    <div role="note" style={{ border: '1px dashed var(--border)', borderRadius: 4, padding: 16, color: 'var(--text-muted, inherit)' }}>
      No sensitive reads yet: no tagged column has been queried in this window. Tag columns under Governance, then run queries that select them.
    </div>
  );
}

function SummaryTable({ f, groupBy, label, flagged }: { f: Filters; groupBy: string; label: string; flagged?: Set<string> }) {
  const q = useSummary(groupBy, f);
  const cols: Column[] = [
    {
      key: 'key',
      label,
      render: (v) => (
        <span>
          {String(v)} {flagged?.has(String(v)) ? <Badge tone="danger">audience flag</Badge> : null}
        </span>
      ),
    },
    { key: 'reads', label: 'Reads', type: 'number', width: 80 },
    { key: 'queries', label: 'Queries', type: 'number', width: 80 },
    { key: 'users', label: 'Users', type: 'number', width: 70 },
    { key: 'rows_read', label: 'Rows read', type: 'number', width: 110 },
    { key: 'last_read', label: 'Last read', type: 'time', width: 140 },
  ];
  return (
    <Async q={q}>
      <DataTable columns={cols} rows={asRows(q.data?.items ?? [])} csvName={`sensitive-reads-by-${groupBy}`} emptyText="No sensitive reads in this window" />
    </Async>
  );
}

function ReadsTable({ f, flagged }: { f: Filters; flagged: Set<string> }) {
  const q = useReads(f);
  const cols: Column[] = [
    { key: 'ts', label: 'Time', type: 'time', width: 150 },
    { key: 'user_name', label: 'User', width: 110 },
    { key: 'tool', label: 'Tool', width: 100 },
    {
      key: 'column_name',
      label: 'Column',
      render: (_v, r) => {
        const name = `${r.fqn}.${r.column_name}`;
        return (
          <span>
            {name} <Badge tone="warn">{String(r.sensitivity)}</Badge>{' '}
            {flagged.has(name) || flagged.has(String(r.fqn)) ? <Badge tone="danger">audience flag</Badge> : null}
          </span>
        );
      },
    },
    {
      key: 'rows_read',
      label: 'Rows',
      type: 'number',
      width: 100,
      render: (v, r) => (v == null ? '' : `${r.rows_approx ? '~' : ''}${fmtNumber(Number(v))}`),
    },
    { key: 'query_id', label: 'Query', width: 190 },
  ];
  return (
    <Async q={q}>
      <DataTable columns={cols} rows={asRows(q.data?.items ?? [])} csvName="sensitive-reads" emptyText="No sensitive reads in this window" />
    </Async>
  );
}

export default function Page() {
  const [f, setF] = useState<Filters>({ days: 30, user: '', tool: '', column: '' });
  const set = (p: Partial<Filters>) => setF((cur) => ({ ...cur, ...p }));
  const auth = useAuthMode();
  const audience = useFeatureInstalled('gov_audience_flagging');
  const flags = useOpenFlags(audience);
  const flagged = useMemo(
    () => new Set((flags.data?.items ?? []).map((x) => (x.column_name ? `${x.fqn}.${x.column_name}` : x.fqn))),
    [flags.data],
  );
  const perDay = useSummary('day', f, 'tool');
  const users = useSummary('user', f);

  const chart = useMemo(() => {
    const tools = [...new Set((perDay.data?.stacks ?? []).map((s) => s.stack))].sort();
    const byDay = new Map<string, Record<string, unknown>>();
    for (const d of perDay.data?.items ?? []) byDay.set(d.key, { day: d.key });
    for (const s of perDay.data?.stacks ?? []) {
      const row = byDay.get(s.key) ?? { day: s.key };
      row[s.stack] = s.reads;
      byDay.set(s.key, row);
    }
    return { tools, data: [...byDay.values()] };
  }, [perDay.data]);

  const totals = perDay.data?.totals;
  const topUsers = (users.data?.items ?? []).slice(0, 8) as SummaryItem[];

  return (
    <div className="sk-stack">
      <PageHeader title="Sensitive column reads" subtitle="Who read tagged columns, through which tool, and how much" />
      {auth.data?.auth_mode === 'header' && (
        <div role="note" className="sk-banner" style={{ border: '1px solid var(--warn)', padding: '6px 10px', borderRadius: 4 }}>
          Identity is self-asserted (header mode): user names in this report are not verified.
        </div>
      )}
      <div className="sk-toolbar">
        <label>
          Window{' '}
          <select value={f.days} onChange={(e) => set({ days: Number(e.target.value) })} aria-label="Window">
            {[7, 30, 90, 365].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
        <input placeholder="User" aria-label="User filter" value={f.user} onChange={(e) => set({ user: e.target.value })} />
        <input placeholder="Tool" aria-label="Tool filter" value={f.tool} onChange={(e) => set({ tool: e.target.value })} />
        <input
          placeholder="catalog.schema.table[.column]"
          aria-label="Column filter"
          value={f.column}
          onChange={(e) => set({ column: e.target.value.toLowerCase() })}
        />
      </div>
      <div className="sk-tiles" style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 12 }}>
        <StatTile label="Reads" value={fmtNumber(totals?.reads ?? 0)} />
        <StatTile label="Queries" value={fmtNumber(totals?.queries ?? 0)} />
        <StatTile label="Users" value={fmtNumber(totals?.users ?? 0)} />
        <StatTile label="Rows read" value={fmtNumber(totals?.rows_read ?? 0, { compact: true })} />
      </div>
      <div className="sk-row-2" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 16 }}>
        <div>
          <h4>Reads per day by tool</h4>
          <Async q={perDay}>
            {chart.data.length === 0 ? (
              <Empty />
            ) : (
              <TimeSeriesChart
                data={chart.data}
                x="day"
                kind="bar"
                stacked
                series={chart.tools.map((t) => ({ key: t, label: t }))}
              />
            )}
          </Async>
        </div>
        <div>
          <h4>Top users by rows read</h4>
          <Async q={users}>
            {topUsers.length === 0 ? (
              <Empty />
            ) : (
              <BarList items={topUsers.map((u) => ({ label: u.key, value: u.rows_read || u.reads }))} />
            )}
          </Async>
        </div>
      </div>
      <Tabs
        urlParam="tab"
        tabs={[
          { id: 'column', label: 'By column', content: <SummaryTable f={f} groupBy="column" label="Column" flagged={flagged} /> },
          { id: 'user', label: 'By user', content: <SummaryTable f={f} groupBy="user" label="User" /> },
          { id: 'tool', label: 'By tool', content: <SummaryTable f={f} groupBy="tool" label="Tool" /> },
          { id: 'reads', label: 'Reads', content: <ReadsTable f={f} flagged={flagged} /> },
        ]}
      />
    </div>
  );
}

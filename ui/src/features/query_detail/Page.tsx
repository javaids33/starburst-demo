import { useMemo, type ReactNode } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { api, useFeatureInstalled } from '../../shell/api';
import { openInEditor } from '../../shell/trino';
import { getFeaturePanels } from '../../shell/extensions';
import type { PublicSettings } from '../../shell/types';
import {
  DataTable,
  EmptyState,
  ErrorState,
  JsonViewer,
  KeyValueList,
  PageHeader,
  RelativeTime,
  SqlBlock,
  Spinner,
  Sparkline,
  StatTile,
  StatusBadge,
  Tabs,
  fmtBytes,
  fmtDuration,
  fmtNumber,
} from '../../shell/components';
import type { Column } from '../../shell/components';
import {
  flattenPlan,
  parseLineage,
  parseOperators,
  parsePlanTree,
  parseSimilar,
  parseSqlInputTables,
  statementLabel,
  timingSegments,
  type Operator,
  type Obj,
} from './model';
import './query_detail.css';

interface Plans {
  plan?: string | null;
  json_plan?: unknown;
  operator_summaries?: unknown;
}
interface QueryRow extends Obj {
  query_id: string;
  state?: string;
  sql?: string;
  plans?: Plans | null;
}

const s = (v: unknown): string | null => (v == null || v === '' ? null : String(v));
const list = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : []);

function Overview({ q }: { q: QueryRow }) {
  const segs = timingSegments(q as never);
  const n = (k: string) => (typeof q[k] === 'number' ? (q[k] as number) : null);
  return (
    <div>
      <div className="qd-timing" role="img" aria-label="timing">
        {segs.map((g) => (
          <div key={g.id} className="qd-seg" data-id={g.id} style={{ width: `${g.pct}%` }} title={`${g.label} ${fmtDuration(g.seconds)}`} />
        ))}
      </div>
      <div className="qd-legend">
        {segs.map((g) => (
          <span key={g.id}>
            {g.label}: {fmtDuration(g.seconds)}
          </span>
        ))}
        <span>Total wall: {fmtDuration(n('wall_s'))}</span>
      </div>
      <div className="qd-grid">
        <StatTile label="CPU time" value={fmtDuration(n('cpu_s'))} />
        <StatTile label="Scheduled time" value={fmtDuration(n('scheduled_s'))} />
        <StatTile label="Physical input" value={`${fmtBytes(n('physical_input_bytes'))} / ${fmtNumber(n('physical_input_rows'), { compact: true })} rows`} />
        <StatTile label="Processed input" value={`${fmtBytes(n('processed_input_bytes'))} / ${fmtNumber(n('processed_input_rows'), { compact: true })} rows`} />
        <StatTile label="Output" value={`${fmtBytes(n('output_bytes'))} / ${fmtNumber(n('output_rows'), { compact: true })} rows`} />
        <StatTile label="Written" value={`${fmtBytes(n('written_bytes'))} / ${fmtNumber(n('written_rows'), { compact: true })} rows`} />
        <StatTile label="Peak user memory" value={fmtBytes(n('peak_user_memory_bytes'))} />
        <StatTile label="Peak total memory" value={fmtBytes(n('peak_total_memory_bytes'))} />
        <StatTile label="Spilled" value={fmtBytes(n('spilled_bytes'))} />
        <StatTile label="Completed splits" value={fmtNumber(n('completed_splits'))} />
      </div>
      <KeyValueList
        items={[
          { label: 'Query ID', value: <span className="qd-mono">{q.query_id}</span> },
          { label: 'Type', value: statementLabel(q.sql, q.query_type) },
          { label: 'Created', value: q.create_time ? <RelativeTime value={String(q.create_time)} /> : null },
          { label: 'Ended', value: q.end_time ? <RelativeTime value={String(q.end_time)} /> : null },
          { label: 'Catalog / schema', value: [s(q.catalog), s(q.schema_name)].filter(Boolean).join(' / ') || null },
          { label: 'Resource group', value: s(q.resource_group) },
          { label: 'Client address', value: s(q.remote_client_address) },
          { label: 'Server version', value: s(q.server_version) },
        ]}
      />
      <div className="qd-section">SQL</div>
      <SqlBlock sql={s(q.sql) ?? ''} height={200} />
    </div>
  );
}

function PlanTab({ plans }: { plans: Plans | null | undefined }) {
  if (!plans?.plan) return <EmptyState title="No plan stored" description="Plans are stored only when store_plans is enabled and the query ran long enough." />;
  return <pre className="qd-pre">{plans.plan}</pre>;
}

function StagesTab({ plans }: { plans: Plans | null | undefined }) {
  const ops = useMemo(() => parseOperators(plans?.operator_summaries), [plans]);
  const tree = useMemo(() => parsePlanTree(plans?.json_plan), [plans]);
  const rows = useMemo(() => flattenPlan(tree, ops), [tree, ops]);
  const maxWall = Math.max(1e-12, ...ops.map((o) => o.wall));
  if (ops.length === 0 && tree.length === 0) {
    return <EmptyState title="No stage or operator data" description="Plans are not stored for this query (store_plans is off or the query was too short)." />;
  }
  const cols: Column<Operator & Obj>[] = [
    { key: 'stageId', label: 'Stage', type: 'number', width: 60 },
    { key: 'operatorType', label: 'Operator', width: 200 },
    { key: 'planNodeId', label: 'Plan node', width: 80 },
    {
      key: 'wall',
      label: 'Wall',
      type: 'duration',
      width: 190,
      render: (v) => (
        <span>
          <span className="qd-bar" style={{ width: `${Math.max(1, ((v as number) / maxWall) * 100)}px` }} /> {fmtDuration(v as number)}
        </span>
      ),
    },
    { key: 'cpu', label: 'CPU', type: 'duration', width: 90 },
    { key: 'inputRows', label: 'Input rows', type: 'number', width: 110 },
    { key: 'outputRows', label: 'Output rows', type: 'number', width: 110 },
    { key: 'blocked', label: 'Blocked', type: 'duration', width: 90 },
  ];
  return (
    <div>
      {rows.length > 0 && (
        <>
          <div className="qd-section">Plan tree</div>
          <table className="qd-table">
            <thead>
              <tr>
                <th>Node</th>
                <th>Id</th>
                <th>Operators</th>
                <th className="num">Wall</th>
                <th className="num">CPU</th>
                <th className="num">In rows</th>
                <th className="num">Out rows</th>
                <th className="num">Blocked</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i} data-testid="plan-row">
                  <td style={{ paddingLeft: 8 + r.depth * 16 }} title={r.node.detail}>
                    {r.node.fragment != null && r.depth === 0 && <span className="qd-chip">stage {r.node.fragment}</span>} {r.node.name}
                  </td>
                  <td className="qd-mono">{r.node.id}</td>
                  <td>{r.stats?.operators.join(', ') ?? '-'}</td>
                  <td className="num">
                    {r.stats ? (
                      <>
                        <span className="qd-bar" style={{ width: `${Math.max(1, (r.stats.wall / maxWall) * 60)}px` }} /> {fmtDuration(r.stats.wall)}
                      </>
                    ) : (
                      '-'
                    )}
                  </td>
                  <td className="num">{r.stats ? fmtDuration(r.stats.cpu) : '-'}</td>
                  <td className="num">{r.stats ? fmtNumber(r.stats.inputRows) : '-'}</td>
                  <td className="num">{r.stats ? fmtNumber(r.stats.outputRows) : '-'}</td>
                  <td className="num">{r.stats ? fmtDuration(r.stats.blocked) : '-'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <div className="qd-section">Operators</div>
      {ops.length === 0 ? <EmptyState title="No operator summaries" /> : <DataTable columns={cols} rows={ops as (Operator & Obj)[]} height={Math.min(420, 60 + ops.length * 28)} csvName="operators" />}
    </div>
  );
}

function TablesTab({ q }: { q: QueryRow }) {
  const recorded = (Array.isArray(q.io_inputs) ? q.io_inputs : []) as Obj[];
  const out = s(q.output_table);
  const outLower = out?.toLowerCase();
  const inputs: Obj[] =
    recorded.length > 0
      ? recorded
      : parseSqlInputTables(q.sql)
          .filter((t) => t.toLowerCase() !== outLower)
          .map((t) => ({ fqn: t, source: 'parsed' }));
  const inputsParsed = recorded.length === 0 && inputs.length > 0;
  const meta = list(q.meta_tables);
  if (inputs.length === 0 && !out && meta.length === 0) return <EmptyState title="No tables" description="This query did not read or write tables." />;
  const cols: Column<Obj>[] = [
    { key: 'fqn', label: 'Table', width: 300 },
    { key: 'snapshotId', label: 'Snapshot', width: 170, render: (v) => <span className="qd-mono">{v == null ? '-' : String(v)}</span> },
    { key: 'columns', label: 'Columns', width: 260, render: (v) => (Array.isArray(v) ? v.join(', ') : '-') },
    { key: 'physicalInputRows', label: 'Rows', type: 'number', width: 100 },
    { key: 'physicalInputBytes', label: 'Bytes', type: 'bytes', width: 100 },
  ];
  return (
    <div>
      <div className="qd-section">Inputs{inputsParsed ? ' (parsed from SQL; the query failed before planning)' : ''}</div>
      {inputs.length === 0 ? <EmptyState title="No input tables" /> : <DataTable columns={cols} rows={inputs} height={Math.min(320, 60 + inputs.length * 28)} />}
      <div className="qd-section">Output</div>
      {out ? (
        <KeyValueList
          items={[
            { label: 'Table', value: <span className="qd-mono">{out}</span> },
            { label: 'Source', value: s(q.output_table_source) },
          ]}
        />
      ) : (
        <div className="sk-muted">None</div>
      )}
      {meta.length > 0 && (
        <>
          <div className="qd-section">Metadata tables read</div>
          <ul>
            {meta.map((m) => (
              <li key={m} className="qd-mono">
                {m}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function LineageTab({ q }: { q: QueryRow }) {
  const l = parseLineage(q.column_lineage);
  if (l.columns.length === 0) return <EmptyState title="No column lineage" description="Lineage is recorded for INSERT / CTAS / MERGE statements that write a table." />;
  return (
    <div>
      <div className="qd-section">
        Writes <span className="qd-mono">{l.output ?? s(q.output_table) ?? ''}</span>
      </div>
      <table className="qd-table">
        <thead>
          <tr>
            <th>Output column</th>
            <th>Source columns</th>
          </tr>
        </thead>
        <tbody>
          {l.columns.map((c) => (
            <tr key={c.column} data-testid="lineage-row">
              <td className="qd-mono">{c.column}</td>
              <td className="qd-mono">{c.sources.length === 0 ? '-' : c.sources.map((x) => `${x.table}.${x.column}`).join(', ')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FailureTab({ q }: { q: QueryRow }) {
  return (
    <div>
      <KeyValueList
        items={[
          { label: 'Error code', value: s(q.error_code) },
          { label: 'Error type', value: s(q.error_type) },
        ]}
      />
      <div className="qd-section">Message</div>
      <pre className="qd-pre" style={{ whiteSpace: 'pre-wrap' }}>
        {s(q.failure_message) ?? 'No message'}
      </pre>
    </div>
  );
}

function SimilarTab({ id, enabled }: { id: string; enabled: boolean }) {
  const sim = useQuery({
    queryKey: ['query_detail', 'similar', id],
    queryFn: () => api.get<unknown>(`/query_history/similar/${encodeURIComponent(id)}`),
    enabled,
    retry: false,
  });
  if (!enabled) return <EmptyState title="Query history is not installed" />;
  if (sim.isLoading) return <Spinner label="Loading similar runs" />;
  if (sim.error) return <ErrorState error={sim.error} />;
  const runs = parseSimilar(sim.data);
  if (runs.length === 0) return <EmptyState title="No earlier runs" description="No earlier query with the same normalized SQL was found." />;
  const chrono = [...runs].sort((a, b) => String(a.end_time).localeCompare(String(b.end_time)));
  const cols: Column<Obj>[] = [
    { key: 'query_id', label: 'Query', width: 260, render: (v) => <Link to={`/insights/queries/${String(v)}`}>{String(v)}</Link> },
    { key: 'end_time', label: 'Ended', type: 'time', width: 190 },
    { key: 'wall_s', label: 'Wall', type: 'duration', width: 100 },
    { key: 'state', label: 'State', width: 110, render: (v) => <StatusBadge state={v as string} /> },
  ];
  return (
    <div>
      <div className="qd-section">Wall time trend ({runs.length} earlier runs)</div>
      <Sparkline values={chrono.map((r) => r.wall_s ?? 0)} width={320} height={40} area />
      <DataTable columns={cols} rows={runs as unknown as Obj[]} height={Math.min(360, 60 + runs.length * 28)} />
    </div>
  );
}

function Header({ q }: { q: QueryRow }) {
  const navigate = useNavigate();
  const settings = useQuery({ queryKey: ['shell', 'settings-public'], queryFn: () => api.get<PublicSettings>('/settings/public'), retry: false, staleTime: 60_000 });
  const trino = settings.data?.public_trino_url;
  const tags = list(q.client_tags);
  const sql = s(q.sql);
  const actions: ReactNode = (
    <>
      {trino && (
        <a className="sk-btn" href={`${trino.replace(/\/$/, '')}/ui/query.html?${q.query_id}`} target="_blank" rel="noreferrer" title="Available while Trino retains the query">
          Open in Trino UI
        </a>
      )}
      {sql && (
        <button type="button" className="sk-btn" onClick={() => openInEditor(navigate, sql, { catalog: s(q.catalog) ?? undefined, schema: s(q.schema_name) ?? undefined })}>
          Open in editor
        </button>
      )}
    </>
  );
  return (
    <>
      <PageHeader title={<span className="qd-mono">{q.query_id}</span>} subtitle={statementLabel(q.sql, q.query_type) ?? undefined} actions={actions} />
      <div className="qd-meta">
        <StatusBadge state={q.state} />
        <span>user: {s(q.user_name) ?? '-'}</span>
        <span>source: {s(q.source) ?? '-'}</span>
        <span>env: {s(q.env) ?? '-'}</span>
        <span>agent: {s(q.user_agent) ?? '-'}</span>
        {tags.map((t) => (
          <span key={t} className="qd-chip">
            {t}
          </span>
        ))}
      </div>
    </>
  );
}

export default function Page() {
  const { id = '' } = useParams();
  const historyInstalled = useFeatureInstalled('query_history');
  const res = useQuery({ queryKey: ['query_detail', id], queryFn: () => api.get<QueryRow>(`/query_events/${encodeURIComponent(id)}`), retry: false });
  if (res.isLoading) return <Spinner label="Loading query" />;
  if (res.error) return <ErrorState error={res.error} onRetry={() => void res.refetch()} />;
  const q = res.data;
  if (!q) return <EmptyState title="Query not found" />;
  const plans = q.plans ?? null;
  const failed = !!(q.failure_message || q.error_code || q.state === 'FAILED');
  const panels = getFeaturePanels('query.detail');
  const tabs = [
    { id: 'overview', label: 'Overview', content: <Overview q={q} /> },
    { id: 'plan', label: 'Plan', content: <PlanTab plans={plans} /> },
    { id: 'stages', label: 'Stages & operators', content: <StagesTab plans={plans} /> },
    { id: 'tables', label: 'Tables', content: <TablesTab q={q} /> },
    { id: 'lineage', label: 'Lineage', content: <LineageTab q={q} /> },
    ...(failed ? [{ id: 'failure', label: 'Failure', content: <FailureTab q={q} /> }] : []),
    { id: 'similar', label: 'Similar runs', content: <SimilarTab id={id} enabled={historyInstalled} /> },
    { id: 'raw', label: 'Raw', content: <JsonViewer value={q} /> },
  ];
  return (
    <div>
      <Header q={q} />
      <Tabs tabs={tabs} urlParam="tab" />
      {panels.map((p) => (
        <section key={p.id} style={{ marginTop: 16 }}>
          <p.Component queryId={q.query_id} query={q} />
        </section>
      ))}
    </div>
  );
}

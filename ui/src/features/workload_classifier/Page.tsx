import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { wc, TYPE_LABEL, WORKLOAD_TYPES, type BreakdownRow, type RuleDraft, type SourceRow, type WorkloadType } from './api';
import { filterSources, matchesText, pivotByType, sourcesByType, totalsByApp, totalsByType } from './model';
import { RulesDrawer } from './RulesDrawer';
import {
  DataTable,
  EmptyState,
  ErrorState,
  FilterBar,
  PageHeader,
  Spinner,
  StatTile,
  TimeSeriesChart,
  type Column,
  useUrlFilters,
} from '../../shell/components';

const SINCE = [
  { value: '1h', label: 'Last 1h' },
  { value: '24h', label: 'Last 24h' },
  { value: '7d', label: 'Last 7 days' },
  { value: '30d', label: 'Last 30 days' },
];
const BUCKETS = [
  { value: 'hour', label: 'Hourly' },
  { value: 'day', label: 'Daily' },
];
const SERIES = WORKLOAD_TYPES.map((t) => ({ key: t, label: TYPE_LABEL[t] }));

const APP_COLUMNS: Column<{ app: string; queries: number; cpu_s: number; wall_s: number }>[] = [
  { key: 'app', label: 'App' },
  { key: 'queries', label: 'Queries', type: 'number' },
  { key: 'cpu_s', label: 'CPU', type: 'duration' },
  { key: 'wall_s', label: 'Wall', type: 'duration' },
];

const SOURCE_COLUMNS: Column<SourceRow>[] = [
  { key: 'source', label: 'Source' },
  { key: 'queries', label: 'Queries', type: 'number' },
  {
    key: 'source_workload_type',
    label: 'Type (source only)',
    render: (v) => TYPE_LABEL[v as WorkloadType] ?? String(v),
  },
  { key: 'rule_id', label: 'Rule', render: (v) => (v == null ? 'none' : `#${String(v)}`) },
  { key: 'last_seen', label: 'Last seen', type: 'time' },
];

export default function WorkloadTypesPage() {
  const [filters, setFilters] = useUrlFilters({ since: '24h', bucket: 'hour' });
  const since = SINCE.some((s) => s.value === filters.since) ? filters.since : '24h';
  const bucket = filters.bucket === 'day' ? 'day' : 'hour';
  const [rulesOpen, setRulesOpen] = useState(false);
  const [srcType, setSrcType] = useState('');
  const [srcQ, setSrcQ] = useState('');
  const [appQ, setAppQ] = useState('');
  const [seed, setSeed] = useState<Partial<RuleDraft> | null>(null);

  const types = useQuery({
    queryKey: ['workload_classifier', 'breakdown', 'type', since, bucket],
    queryFn: () => wc.breakdown('type', since, bucket),
  });
  const apps = useQuery({
    queryKey: ['workload_classifier', 'breakdown', 'app', since, bucket],
    queryFn: () => wc.breakdown('app', since, bucket),
  });
  const sources = useQuery({
    queryKey: ['workload_classifier', 'sources', since],
    queryFn: () => wc.sources(since),
  });

  const typeRows: BreakdownRow[] = useMemo(() => types.data?.items ?? [], [types.data]);
  const stacked = useMemo(() => pivotByType(typeRows), [typeRows]);
  const totals = useMemo(() => totalsByType(typeRows), [typeRows]);
  const appTotals = useMemo(() => totalsByApp(apps.data?.items ?? []), [apps.data]);
  const srcRows = useMemo(() => filterSources(sources.data?.items ?? [], srcType, srcQ), [sources.data, srcType, srcQ]);
  const srcSummary = useMemo(() => sourcesByType(sources.data?.items ?? []), [sources.data]);
  const appRows = useMemo(() => appTotals.filter((a) => matchesText(a.app, appQ)), [appTotals, appQ]);
  const all = Object.values(totals).reduce((a, b) => a + b, 0);
  const share = (t: WorkloadType) => (all ? `${Math.round((totals[t] / all) * 100)}%` : '–');

  return (
    <div>
      <PageHeader
        title="Workload types"
        subtitle="Queries classified as ad hoc, dashboard, workflow or prod app, from the Trino event stream"
        actions={
          <button type="button" className="sk-btn" onClick={() => { setSeed(null); setRulesOpen(true); }}>
            Rules
          </button>
        }
      />
      <FilterBar
        fields={[
          { key: 'since', label: 'Window', type: 'select', options: SINCE },
          { key: 'bucket', label: 'Bucket', type: 'select', options: BUCKETS },
        ]}
        value={{ since, bucket }}
        onChange={(v) => setFilters(v)}
      />

      <div className="sk-row" style={{ flexWrap: 'wrap', gap: 12 }}>
        <StatTile label="Queries" value={all.toLocaleString()} />
        <StatTile label="Prod app" value={share('prod_app')} />
        <StatTile label="Dashboard" value={share('dashboard')} />
        <StatTile label="Unknown" value={share('unknown')} />
      </div>

      <h3>Queries by type over time</h3>
      {types.isLoading && <Spinner label="Loading breakdown" />}
      {types.error && <ErrorState error={types.error} onRetry={() => void types.refetch()} />}
      {types.data &&
        (stacked.length ? (
          <TimeSeriesChart data={stacked} series={SERIES} x="label" kind="bar" stacked height={260} />
        ) : (
          <EmptyState title="No completed queries in this window" description="Run a query, or widen the window." />
        ))}

      <h3>Apps</h3>
      {apps.error && <ErrorState error={apps.error} onRetry={() => void apps.refetch()} />}
      <input type="search" className="sk-input" placeholder="Search apps" aria-label="Search apps" value={appQ} onChange={(e) => setAppQ(e.target.value)} />
      {apps.data && (
        <DataTable columns={APP_COLUMNS} rows={appRows} height={260} csvName="workload-apps" emptyText="No apps in this window" />
      )}

      <h3>Source discovery</h3>
      <p className="sk-muted">Sources without a matching rule show as unknown. Click a row to add a rule for it.</p>
      {sources.data && (
        <div className="sk-row" style={{ flexWrap: 'wrap', gap: 12 }}>
          {WORKLOAD_TYPES.map((t) => {
            const e = srcSummary[t];
            return (
              <StatTile
                key={t}
                label={`${TYPE_LABEL[t]} sources${e ? ': ' + e.names.slice(0, 3).join(', ') : ''}`}
                value={e ? `${e.sources} (${e.queries.toLocaleString()} queries)` : '0'}
              />
            );
          })}
        </div>
      )}
      <div className="sk-row" style={{ gap: 8 }}>
        <select className="sk-select" aria-label="Filter by type" value={srcType} onChange={(e) => setSrcType(e.target.value)}>
          <option value="">All types</option>
          {[...WORKLOAD_TYPES, 'unknown'].map((t) => (
            <option key={t} value={t}>{TYPE_LABEL[t as WorkloadType] ?? t}</option>
          ))}
        </select>
        <input type="search" className="sk-input" placeholder="Search sources" aria-label="Search sources" value={srcQ} onChange={(e) => setSrcQ(e.target.value)} />
      </div>
      {sources.error && <ErrorState error={sources.error} onRetry={() => void sources.refetch()} />}
      {sources.data && (
        <DataTable
          columns={SOURCE_COLUMNS}
          rows={srcRows}
          height={260}
          csvName="workload-sources"
          emptyText="No sources in this window"
          onRowClick={(row) => {
            setSeed({ match_field: 'source', match_op: 'equals', pattern: row.source, workload_type: row.source_workload_type === 'unknown' ? 'adhoc' : row.source_workload_type });
            setRulesOpen(true);
          }}
        />
      )}

      <RulesDrawer open={rulesOpen} onClose={() => setRulesOpen(false)} seed={seed} />
    </div>
  );
}

import { useState, type ChangeEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api, useFeatures, useFeatureInstalled } from '../../shell/api';
import {
  BarList,
  DataTable,
  EmptyState,
  ErrorState,
  FilterBar,
  PageHeader,
  Spinner,
  StatTile,
  StatusBadge,
  Tabs,
  fmtNumber,
  useUrlFilters,
  type Column,
  type FilterField,
  type Row,
} from '../../shell/components';
import { fmtPct, includePlatform, pathFor, queryParams, type Summary, type ErrorItem, type Page as PageResult } from './model';

export const PAGE_SIZE = 50;
const RANGES = [
  { value: '1h', label: 'Last 1 hour' },
  { value: '24h', label: 'Last 24 hours' },
  { value: '7d', label: 'Last 7 days' },
  { value: '30d', label: 'Last 30 days' },
];
const STATES = ['QUEUED', 'PLANNING', 'STARTING', 'RUNNING', 'FINISHING', 'FINISHED', 'FAILED', 'UNKNOWN'];
const QUERY_TYPES = ['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'MERGE', 'DATA_DEFINITION', 'EXPLAIN', 'ANALYZE', 'DESCRIBE'];

const DEFAULTS = {
  since: '24h',
  user: '',
  source: '',
  state: '',
  query_type: '',
  tag: '',
  table: '',
  text: '',
  platform: '',
};

const FIELDS: FilterField[] = [
  { key: 'user', label: 'User', placeholder: 'user name' },
  { key: 'source', label: 'Source', placeholder: 'console-ui' },
  {
    key: 'state',
    label: 'State',
    type: 'select',
    options: STATES.map((s) => ({ value: s, label: s })),
  },
  {
    key: 'query_type',
    label: 'Type',
    type: 'select',
    options: QUERY_TYPES.map((s) => ({ value: s, label: s })),
  },
  { key: 'tag', label: 'Tag', placeholder: 'client tag' },
  { key: 'table', label: 'Table', placeholder: 'catalog.schema.table' },
  { key: 'text', label: 'SQL text', placeholder: 'contains...' },
];

const EVENT_COLUMNS: Column[] = [
  { key: 'end_time', label: 'Finished', type: 'time', width: 170 },
  { key: 'state', label: 'State', width: 110, render: (v) => <StatusBadge state={String(v ?? '')} /> },
  { key: 'user_name', label: 'User', width: 120 },
  { key: 'source', label: 'Source', width: 120 },
  { key: 'query_type', label: 'Type', width: 110 },
  { key: 'wall_s', label: 'Wall', type: 'duration', width: 90 },
  { key: 'cpu_s', label: 'CPU', type: 'duration', width: 90 },
  { key: 'physical_input_bytes', label: 'Scanned', type: 'bytes', width: 100 },
  { key: 'error_code', label: 'Error', width: 150 },
  {
    key: 'sql',
    label: 'SQL',
    width: 420,
    render: (v) => <span title={String(v ?? '')}>{String(v ?? '').slice(0, 160)}</span>,
  },
];

const ERROR_COLUMNS: Column[] = [
  { key: 'error_code', label: 'Error', width: 180 },
  { key: 'error_type', label: 'Type', width: 130 },
  { key: 'count', label: 'Count', type: 'number', width: 90 },
  { key: 'sample_query_id', label: 'Sample query', width: 200 },
  { key: 'sample_message', label: 'Sample message' },
];

export default function QueryHistoryPage() {
  const navigate = useNavigate();
  const features = useFeatures();
  const installed = useFeatureInstalled('query_history');
  const [filters, setFilters] = useUrlFilters(DEFAULTS);
  const [page, setPage] = useState(1);
  const withPlatform = includePlatform(filters);
  const params = queryParams(filters, page, PAGE_SIZE);

  const events = useQuery({
    queryKey: ['query_history', 'events', params],
    queryFn: () => api.get<PageResult<Row>>('/query_events', params),
    placeholderData: keepPreviousData,
    enabled: installed,
  });
  const summary = useQuery({
    queryKey: ['query_history', 'summary', filters.since, withPlatform],
    queryFn: () =>
      api.get<Summary>('/query_history/summary', { since: filters.since, exclude_platform: String(!withPlatform) }),
    enabled: installed,
  });
  const errors = useQuery({
    queryKey: ['query_history', 'errors', filters.since, withPlatform],
    queryFn: () =>
      api.get<{ items: ErrorItem[] }>('/query_history/errors/top', {
        since: filters.since,
        limit: 50,
        exclude_platform: String(!withPlatform),
      }),
    enabled: installed,
  });

  if (features.isLoading) return <Spinner label="Loading..." />;
  if (!installed) {
    return (
      <EmptyState
        title="Query history is not available"
        description="The query_history feature is not running on this API."
      />
    );
  }

  const changeFilters = (next: Parameters<typeof setFilters>[0]) => {
    setFilters(next);
    setPage(1);
  };
  const onRange = (e: ChangeEvent<HTMLSelectElement>) => changeFilters({ since: e.target.value });
  const onFilterBar = (next: Record<string, string>) => changeFilters(next as Partial<typeof DEFAULTS>);
  const goDetail = (id: unknown) => {
    if (id) navigate(pathFor(String(id)));
  };

  const counts = summary.data?.counts_by_state ?? {};
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const failed = counts.FAILED ?? 0;
  const finished = counts.FINISHED ?? 0;

  const range = (
    <>
      <label className="sk-check">
        <input
          type="checkbox"
          checked={withPlatform}
          onChange={(e) => changeFilters({ platform: e.target.checked ? '1' : '' })}
        />{' '}
        Include platform traffic
      </label>
    <select className="sk-input" aria-label="Time range" value={filters.since} onChange={onRange}>
      {RANGES.map((r) => (
        <option key={r.value} value={r.value}>
          {r.label}
        </option>
      ))}
    </select>
    </>
  );

  const queriesView = (
    <div>
      <FilterBar fields={FIELDS} value={filters} onChange={onFilterBar} />
      {events.error ? (
        <ErrorState error={events.error} onRetry={() => void events.refetch()} />
      ) : events.isLoading ? (
        <Spinner label="Loading queries..." />
      ) : (
        <DataTable<Row>
          columns={EVENT_COLUMNS}
          rows={events.data?.items ?? []}
          sortable={false}
          csvName="query_history"
          emptyText="No queries match these filters"
          onRowClick={(r) => goDetail(r.query_id)}
          serverPaging={{
            total: events.data?.total ?? 0,
            page,
            pageSize: PAGE_SIZE,
            onPage: setPage,
          }}
        />
      )}
    </div>
  );

  const failuresView = errors.error ? (
    <ErrorState error={errors.error} onRetry={() => void errors.refetch()} />
  ) : errors.isLoading ? (
    <Spinner label="Loading failures..." />
  ) : (
    <DataTable<Row>
      columns={ERROR_COLUMNS}
      rows={(errors.data?.items ?? []) as unknown as Row[]}
      sortable={false}
      csvName="query_failures"
      emptyText="No failed queries in this range"
      onRowClick={(r) => goDetail(r.sample_query_id)}
    />
  );

  return (
    <div>
      <PageHeader
        title="Query history"
        subtitle={
          withPlatform
            ? 'Recent Trino queries from the event listener, including platform and acceptance traffic.'
            : 'Recent Trino queries from the event listener. Platform and acceptance traffic is hidden.'
        }
        actions={range}
      />
      <div className="sk-stat-row">
        <StatTile label="Queries" value={fmtNumber(total)} />
        <StatTile label="Finished" value={fmtNumber(finished)} />
        <StatTile label="Failed" value={fmtNumber(failed)} />
        <StatTile label="Failure rate" value={fmtPct(failed, total)} />
      </div>
      {summary.data && summary.data.top_slowest.length > 0 && (
        <section>
          <h3>Slowest in range</h3>
          <BarList
            items={summary.data.top_slowest.map((q) => ({
              label: `${q.query_id}  ${q.user_name ?? ''}  ${String(q.sql ?? '').slice(0, 80)}`,
              value: Number(q.wall_s ?? 0),
              href: pathFor(q.query_id),
            }))}
            format={(n) => `${fmtNumber(n, { digits: 1 })} s`}
          />
        </section>
      )}
      <Tabs
        urlParam="view"
        tabs={[
          { id: 'queries', label: 'Queries', content: queriesView },
          { id: 'failures', label: 'Failures', content: failuresView },
        ]}
      />
    </div>
  );
}

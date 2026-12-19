import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, FilterBar, PageHeader, RelativeTime, Spinner, StatTile, StatusBadge, Tabs,
  fmtNumber, useUrlFilters, type Column,
} from '../../shell/components';
import IncidentDrawer from './IncidentDrawer';
import {
  DEFAULT_FILTERS, drillPatch, noiseLabel, toParams, type GroupBy, type IncidentFilters,
} from './model';
import { KINDS, type Bucket, type IncidentListResponse, type IncidentRow, type IncidentSummary } from './types';

const COLUMNS: Column<IncidentRow>[] = [
  { key: 'severity', label: 'Severity', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'status', label: 'Status', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'kind', label: 'Kind', width: 150, render: (v) => <span className="sk-badge" data-tone="muted">{String(v)}</span> },
  { key: 'title', label: 'Title', width: 420 },
  {
    key: 'fqn', label: 'Object', width: 300,
    render: (v, r) => (
      <>
        {v ? String(v) : '-'}
        {r.noise && <span className="sk-badge inc-noise" data-tone="muted" title="test or synthetic">test</span>}
      </>
    ),
  },
  { key: 'team', label: 'Team', width: 120 },
  { key: 'count', label: 'Count', type: 'number', width: 70 },
  { key: 'last_seen_at', label: 'Last seen', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
];

interface Row {
  key: string;
  bucket: Bucket;
}

function GroupList({ by, rows, onPick, active }: { by: GroupBy; rows: Row[]; onPick: (by: GroupBy, key: string) => void; active: string }) {
  if (rows.length === 0) return <div className="inc-muted">Nothing to group.</div>;
  return (
    <ul className="inc-groups" aria-label={`Incidents by ${by}`}>
      {rows.map(({ key, bucket }) => (
        <li key={key}>
          <button
            type="button"
            className="inc-group"
            data-group={`${by}:${key}`}
            data-active={active === key}
            onClick={() => onPick(by, key)}
            title={`Filter by ${key}`}
          >
            <span className="inc-group-name">{key}</span>
            <span className="inc-group-num" title="incidents">{fmtNumber(bucket.incidents)}</span>
            <span className="inc-group-sub" title="occurrences / open / critical">
              {fmtNumber(bucket.occurrences)}x · {fmtNumber(bucket.open)} open
              {bucket.critical > 0 && <strong className="inc-crit"> · {bucket.critical} critical</strong>}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export default function Page() {
  const [filters, setFilters] = useUrlFilters<IncidentFilters>(DEFAULT_FILTERS);
  const [selected, setSelected] = useState<number | null>(null);
  const params = toParams(filters);
  const list = useQuery({
    queryKey: ['incidents', 'list', params],
    queryFn: () => api.get<IncidentListResponse>('/incidents', { ...params, limit: 500 }),
    refetchInterval: 15_000,
  });
  const summary = useQuery({
    queryKey: ['incidents', 'summary', params, filters.object_level],
    queryFn: () => api.get<IncidentSummary>('/incidents/summary', { ...params, object_level: filters.object_level, limit: 25 }),
    refetchInterval: 15_000,
  });
  const showNoise = filters.show_noise === '1';
  const pick = (by: GroupBy, key: string) => {
    const patch = drillPatch(by, key);
    const same = Object.entries(patch).every(([k, v]) => filters[k] === v);
    setFilters(same ? Object.fromEntries(Object.keys(patch).map((k) => [k, ''])) : patch);
  };
  const s = summary.data?.totals ? summary.data : undefined;
  const teamOptions = (s?.team ?? []).map((t) => ({ value: t.team, label: `${t.team} (${t.incidents})` }));

  return (
    <div>
      <PageHeader
        title="Incidents"
        subtitle="Failed writes, failed runs and cluster outages, grouped by kind, object and team"
        actions={
          <label className="inc-noise-toggle" title="accept_*, scratch_* and test_* objects or users">
            <input
              type="checkbox"
              checked={showNoise}
              onChange={(e) => setFilters({ show_noise: e.target.checked ? '1' : '' })}
            />
            Show test and synthetic
          </label>
        }
      />
      <FilterBar
        value={filters}
        onChange={setFilters}
        fields={[
          {
            key: 'status', label: 'Status', type: 'select',
            options: ['active', 'open', 'ack', 'resolved'].map((x) => ({ value: x, label: x })),
          },
          { key: 'kind', label: 'Kind', type: 'select', options: KINDS.map((k) => ({ value: k, label: k })) },
          {
            key: 'severity', label: 'Severity', type: 'select',
            options: ['critical', 'warning', 'info'].map((x) => ({ value: x, label: x })),
          },
          { key: 'team', label: 'Team', type: 'select', options: teamOptions },
          { key: 'q', label: 'Search', placeholder: 'title or object contains...' },
          { key: 'fqn', label: 'Object', placeholder: 'catalog, schema or table (contains)' },
        ]}
      />

      {s && (
        <>
          <div className="inc-tiles">
            <StatTile label="Incidents" value={fmtNumber(s.totals.incidents)} />
            <StatTile label="Occurrences" value={fmtNumber(s.totals.occurrences)} />
            <StatTile label="Open" value={fmtNumber(s.totals.open)} />
            <StatTile label="Critical open" value={fmtNumber(s.totals.critical)} />
          </div>
          <p className="inc-noise-note" data-testid="noise-note">{noiseLabel(s.totals.noise_hidden, showNoise)}</p>
          <Tabs
            urlParam="group"
            tabs={[
              { id: 'kind', label: 'By kind', content: <GroupList by="kind" active={filters.kind} onPick={pick} rows={(s.kind ?? []).map((b) => ({ key: b.kind, bucket: b }))} /> },
              {
                id: 'object',
                label: 'By object',
                content: (
                  <>
                    <label className="inc-level">
                      level
                      <select
                        className="sk-input"
                        aria-label="object level"
                        value={filters.object_level}
                        onChange={(e) => setFilters({ object_level: e.target.value })}
                      >
                        <option value="table">table</option>
                        <option value="schema">schema</option>
                        <option value="catalog">catalog</option>
                      </select>
                    </label>
                    <GroupList by="object" active={filters.fqn} onPick={pick} rows={(s.object ?? []).map((b) => ({ key: b.object, bucket: b }))} />
                  </>
                ),
              },
              { id: 'team', label: 'By team', content: <GroupList by="team" active={filters.team} onPick={pick} rows={(s.team ?? []).map((b) => ({ key: b.team, bucket: b }))} /> },
            ]}
          />
        </>
      )}

      {list.isLoading && <Spinner />}
      {list.error && <ErrorState error={list.error} onRetry={() => void list.refetch()} />}
      {list.data && list.data.items.length === 0 && (
        <EmptyState
          title="No incidents"
          description={
            list.data.noise_hidden > 0
              ? `Nothing matches these filters. ${list.data.noise_hidden} test or synthetic incidents are hidden.`
              : 'Nothing matches these filters.'
          }
        />
      )}
      {list.data && list.data.items.length > 0 && (
        <DataTable columns={COLUMNS} rows={list.data.items} onRowClick={(r) => setSelected(r.id)} csvName="incidents" />
      )}
      <IncidentDrawer id={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

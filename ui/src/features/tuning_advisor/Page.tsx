import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api, useFeatureInstalled, useFeatures } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, FilterBar, PageHeader, RelativeTime, Spinner, StatusBadge, useUrlFilters, type Column,
} from '../../shell/components';
import { FindingDrawer } from './FindingDrawer';
import { STATUSES, type Finding, type FindingList } from './types';

export const RULE_NAMES: Record<string, string> = {
  R1: 'Queueing',
  R2: 'Spill',
  R3: 'Limits',
  R4: 'Planning',
  R5: 'Small files',
  R6: 'JDBC',
  R7: 'Read/write',
  R8: 'Snapshots',
  R9: 'Partitioning',
};

export const ruleLabel = (id: string) => (RULE_NAMES[id] ? `${id} ${RULE_NAMES[id]}` : id);

const COLUMNS: Column<Finding>[] = [
  { key: 'severity', label: 'Severity', width: 110, render: (v) => <StatusBadge state={String(v)} /> },
  {
    key: 'rule_id', label: 'Rule', width: 130,
    render: (v) => <span title={ruleLabel(String(v))}>{ruleLabel(String(v))}</span>,
  },
  {
    key: 'title', label: 'Finding',
    render: (v, row) => <span title={`${String(v)}

${(row as Finding).recommendation}`}>{String(v)}</span>,
  },
  {
    key: 'scope_name', label: 'Scope', width: 200,
    render: (v, row) => <span title={`${(row as Finding).scope_type}: ${String(v)}`}>{String(v)}</span>,
  },
  {
    key: 'evidence', label: 'Queries', type: 'number', width: 80,
    render: (v) => String(Array.isArray(v) ? v.length : 0),
  },
  { key: 'status', label: 'Status', width: 100 },
  { key: 'last_seen', label: 'Last seen', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
];

export default function Page() {
  const feats = useFeatures();
  const installed = useFeatureInstalled('tuning_advisor');
  const [filters, setFilters] = useUrlFilters({ status: 'open' });
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const status = filters.status === 'all' ? undefined : filters.status;

  const q = useQuery({
    queryKey: ['tuning_advisor', 'findings', status ?? 'all'],
    queryFn: () => api.get<FindingList>('/tuning_advisor/findings', { status }),
    enabled: installed,
    refetchInterval: 60_000,
  });

  if (feats.isLoading) return <Spinner label="Loading" />;
  if (!installed) {
    return (
      <EmptyState
        title="Tuning advisor is not available"
        description="The tuning_advisor API is not installed or failed to load. Check the feature status on the API."
      />
    );
  }

  const items = q.data?.items ?? [];
  const selected = items.find((f) => f.id === selectedId) ?? null;

  return (
    <div>
      <PageHeader
        title="Tuning advisor"
        subtitle="Config findings from recent query history, with the sample queries that back each one"
      />
      <FilterBar
        value={filters}
        onChange={setFilters}
        fields={[
          {
            key: 'status', label: 'Status', type: 'select',
            options: [...STATUSES, 'all'].map((s) => ({ value: s, label: s })),
          },
        ]}
      />
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {q.data && items.length === 0 && (
        <EmptyState title="No findings" description={status ? `No ${status} findings.` : 'No findings yet. Run the advisor to scan recent queries.'} />
      )}
      {items.length > 0 && (
        <DataTable columns={COLUMNS} rows={items} onRowClick={(r) => setSelectedId(r.id)} csvName="tuning-findings" />
      )}
      {selected && <FindingDrawer key={selected.id} finding={selected} onClose={() => setSelectedId(null)} />}
    </div>
  );
}

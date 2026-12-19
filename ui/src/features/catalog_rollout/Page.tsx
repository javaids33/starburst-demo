import { useFeatures } from '../../shell/api';
import { DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, type Column } from '../../shell/components';
import { useSearchParams } from 'react-router-dom';
import { FEATURE_ID, useRollouts } from './api';
import RunDetail from './RunDetail';
import Wizard from './Wizard';
import { rolloutTone } from './model';
import type { RolloutRun } from './types';

type Row = {
  id: number;
  catalog: string;
  state: string;
  versions: string;
  started_at: string;
  requested_by: string;
  reason: string;
};

const COLUMNS: Column<Row>[] = [
  { key: 'id', label: 'ID', type: 'number', width: 70 },
  { key: 'catalog', label: 'Catalog', width: 160 },
  {
    key: 'state', label: 'State', width: 120,
    render: (v) => <span className="sk-badge" data-tone={rolloutTone(String(v))}>{String(v).replace('_', ' ')}</span>,
  },
  { key: 'versions', label: 'Versions', width: 120 },
  { key: 'started_at', label: 'Started', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
  { key: 'requested_by', label: 'Requested by', width: 130 },
  { key: 'reason', label: 'Reason' },
];

function toRow(r: RolloutRun): Row {
  return {
    id: r.id,
    catalog: r.catalog,
    state: r.state,
    versions: `v${r.from_version ?? '?'} to v${r.to_version ?? '?'}`,
    started_at: r.started_at,
    requested_by: r.requested_by ?? '',
    reason: r.reason ?? '',
  };
}

export default function Page() {
  const [params, setParams] = useSearchParams();
  const features = useFeatures();
  const list = useRollouts();
  const runParam = params.get('run');
  const runId = runParam && /^\d+$/.test(runParam) ? Number(runParam) : null;
  const creating = params.get('new') === '1';

  if (features.isLoading) return <Spinner label="Loading" />;
  const installed = !!features.data?.some((f) => f.id === FEATURE_ID && f.status === 'ok');
  if (!installed) {
    return (
      <EmptyState
        title="Catalog rollouts are not installed"
        description="The catalog_rollout API feature is disabled or failed to load."
      />
    );
  }

  const toList = () => setParams({});
  if (creating) {
    return (
      <div>
        <PageHeader title="New catalog rollout" subtitle="Canary a config change, probe it, watch error rate and p95, roll back automatically on breach" />
        <Wizard onCreated={(id) => setParams({ run: String(id) })} onCancel={toList} />
      </div>
    );
  }
  if (runId != null) return <RunDetail id={runId} onBack={toList} />;

  return (
    <div>
      <PageHeader
        title="Catalog rollouts"
        subtitle="Live connector config changes with a canary, watch window and automatic rollback"
        actions={
          <button type="button" className="sk-btn sk-btn-primary" onClick={() => setParams({ new: '1' })}>
            New rollout
          </button>
        }
      />
      {list.isLoading && <Spinner />}
      {list.error && <ErrorState error={list.error} onRetry={() => void list.refetch()} />}
      {list.data && list.data.items.length === 0 && (
        <EmptyState title="No rollouts yet" description="Start one to canary a catalog config change." />
      )}
      {list.data && list.data.items.length > 0 && (
        <DataTable
          columns={COLUMNS}
          rows={list.data.items.map(toRow)}
          onRowClick={(r) => setParams({ run: String(r.id) })}
          csvName="catalog-rollouts"
        />
      )}
    </div>
  );
}

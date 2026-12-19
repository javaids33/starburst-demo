import { useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  ConfirmDialog, DataTable, Drawer, EmptyState, ErrorState, KeyValueList, PageHeader, RelativeTime, Spinner,
  errorMessage, pushToast, type Column,
} from '../../shell/components';
import { PolicyForm } from './PolicyForm';
import { policyPath } from './api';
import { usePolicies, useResults } from './api';
import { ACTION_LABEL, cronOf, ACTIONS, type MaintenanceResult, type Policy } from './types';

type Row = Policy & Record<string, unknown>;

const columns: Column<Row>[] = [
  { key: 'table_fqn', label: 'Table', width: 260 },
  { key: 'optimize_cron', label: 'Optimize', width: 130, render: (v) => (v ? String(v) : '-') },
  { key: 'expire_cron', label: 'Expire', width: 130, render: (v) => (v ? String(v) : '-') },
  { key: 'orphan_cron', label: 'Orphans', width: 130, render: (v) => (v ? String(v) : '-') },
  { key: 'retention_days', label: 'Retention (d)', type: 'number', width: 110 },
  { key: 'enabled', label: 'State', width: 90, render: (v) => (v ? 'enabled' : 'paused') },
  { key: 'owner', label: 'Owner', width: 120, render: (v) => (v ? String(v) : '-') },
  { key: 'updated_at', label: 'Updated', width: 120, render: (v) => (v ? <RelativeTime value={String(v)} /> : '-') },
];

function ResultsTable({ policyId }: { policyId: string }) {
  const q = useResults({ policyId, limit: 50 });
  const rows = useMemo(
    () => (q.data?.items ?? []).map((r: MaintenanceResult) => ({
      ...r,
      state: r.result.state ?? '-',
      counts: r.result.counts && Object.keys(r.result.counts).length ? JSON.stringify(r.result.counts) : '-',
      error: r.result.error ?? '',
    })),
    [q.data],
  );
  if (q.isLoading) return <Spinner label="Loading results" />;
  if (q.error) return <ErrorState error={q.error} />;
  return (
    <DataTable
      columns={[
        { key: 'ts', label: 'When', type: 'time', width: 170 },
        { key: 'action', label: 'Action', width: 130 },
        { key: 'state', label: 'State', width: 100 },
        { key: 'counts', label: 'Counts' },
        { key: 'error', label: 'Error' },
      ]}
      rows={rows}
      height={260}
      csvName="maintenance-results"
      emptyText="No runs recorded yet"
    />
  );
}

function PolicyDetail({ policy, onChanged, onDeleted }: { policy: Policy; onChanged: (p: Policy) => void; onDeleted: () => void }) {
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: () => api.del(policyPath(policy.id)),
    onSuccess: () => {
      setDeleting(false);
      pushToast('Policy deleted', 'success');
      void qc.invalidateQueries({ queryKey: ['iceberg_maintenance'] });
      onDeleted();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  return (
    <div className="sk-stack">
      <KeyValueList
        items={[
          { label: 'Table', value: policy.table_fqn },
          ...ACTIONS.map((a) => ({ label: ACTION_LABEL[a], value: cronOf(policy, a) ?? 'not scheduled' })),
          { label: 'Retention', value: `${policy.retention_days} days` },
          { label: 'State', value: policy.enabled ? 'enabled' : 'paused' },
          { label: 'Owner', value: policy.owner ?? '-' },
        ]}
      />
      <div className="sk-row">
        <button type="button" className="sk-btn" onClick={() => setEditing(true)}>Edit</button>
        <button type="button" className="sk-btn sk-btn-danger" onClick={() => setDeleting(true)}>Delete</button>
      </div>
      <h4>Recent runs</h4>
      <ResultsTable policyId={policy.id} />
      <PolicyForm open={editing} policy={policy} onClose={() => setEditing(false)} onSaved={onChanged} />
      <ConfirmDialog
        open={deleting}
        title={`Delete the maintenance policy for ${policy.table_fqn}?`}
        body="Its generated jobs are disabled and its schedules paused. Run history is removed with the policy."
        confirmText="Delete policy"
        typedName={policy.table_fqn}
        danger
        onCancel={() => setDeleting(false)}
        onConfirm={() => remove.mutate()}
      />
    </div>
  );
}

export default function MaintenancePage() {
  const list = usePolicies();
  const [creating, setCreating] = useState(false);
  const [selected, setSelected] = useState<Policy | null>(null);
  const rows = (list.data?.items ?? []) as Row[];

  return (
    <div className="sk-page">
      <PageHeader
        title="Iceberg maintenance"
        subtitle="Scheduled OPTIMIZE, expire_snapshots and remove_orphan_files per table"
        actions={<button type="button" className="sk-btn sk-btn-primary" onClick={() => setCreating(true)}>New policy</button>}
      />
      {list.isLoading && <Spinner label="Loading policies" />}
      {list.error && <ErrorState error={list.error} onRetry={() => void list.refetch()} />}
      {!list.isLoading && !list.error && rows.length === 0 && (
        <EmptyState title="No maintenance policies" description="Create a policy to schedule table maintenance." />
      )}
      {rows.length > 0 && (
        <DataTable<Row> columns={columns} rows={rows} height={420} csvName="maintenance-policies" onRowClick={(r) => setSelected(r)} />
      )}
      <Drawer open={!!selected} onClose={() => setSelected(null)} title={selected ? `Policy: ${selected.table_fqn}` : ''} width={760}>
        {selected && (
          <PolicyDetail
            policy={selected}
            onChanged={(p) => setSelected(p)}
            onDeleted={() => setSelected(null)}
          />
        )}
      </Drawer>
      <PolicyForm open={creating} onClose={() => setCreating(false)} />
    </div>
  );
}

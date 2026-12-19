import { useState } from 'react';
import { EmptyState, ErrorState, KeyValueList, Spinner } from '../../shell/components';
import { useFeatureInstalled } from '../../shell/api';
import type { TableCtx } from '../../shell/extensions';
import { PolicyForm } from './PolicyForm';
import { usePolicies, useResults } from './api';
import { ACTION_LABEL, ACTIONS, cronOf } from './types';

/** "Maintenance" tab on Iceberg tables (registered in index.tsx). Renders nothing when the feature is absent. */
export default function PolicyTab({ table }: { table: TableCtx }) {
  const installed = useFeatureInstalled('iceberg_maintenance');
  const fqn = `${table.catalog}.${table.schema}.${table.table}`.toLowerCase();
  const list = usePolicies(fqn);
  const policy = list.data?.items[0];
  const results = useResults({ table: fqn, limit: 20 });
  const [editing, setEditing] = useState(false);

  if (!installed) return null;
  if (list.isLoading) return <Spinner label="Loading maintenance policy" />;
  if (list.error) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
  if (!policy) {
    return (
      <div className="sk-stack">
        <EmptyState
          title="No maintenance policy"
          description={`Schedule OPTIMIZE, snapshot expiry and orphan-file cleanup for ${fqn}.`}
          action={<button type="button" className="sk-btn sk-btn-primary" onClick={() => setEditing(true)}>Create policy</button>}
        />
        <PolicyForm open={editing} table={fqn} onClose={() => setEditing(false)} />
      </div>
    );
  }
  return (
    <div className="sk-stack">
      <KeyValueList
        items={[
          ...ACTIONS.map((a) => ({ label: ACTION_LABEL[a], value: cronOf(policy, a) ?? 'not scheduled' })),
          { label: 'Retention', value: `${policy.retention_days} days` },
          { label: 'State', value: policy.enabled ? 'enabled' : 'paused' },
        ]}
      />
      <div className="sk-row">
        <button type="button" className="sk-btn" onClick={() => setEditing(true)}>Edit policy</button>
      </div>
      <h4>Recent runs</h4>
      {results.isLoading && <Spinner label="Loading runs" />}
      {results.error && <ErrorState error={results.error} />}
      {(results.data?.items ?? []).length === 0 && !results.isLoading && <div className="sk-muted">No runs recorded yet.</div>}
      <ul className="sk-list">
        {(results.data?.items ?? []).map((r) => (
          <li key={r.id} className="sk-mono">
            {r.ts} {ACTION_LABEL[r.action]}: {r.result.state ?? '-'}
            {r.result.counts && Object.keys(r.result.counts).length > 0 ? ` ${JSON.stringify(r.result.counts)}` : ''}
          </li>
        ))}
      </ul>
      <PolicyForm open={editing} policy={policy} onClose={() => setEditing(false)} />
    </div>
  );
}

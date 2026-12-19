import { useState } from 'react';
import { useFeatureInstalled } from '../../shell/api';
import {
  DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, type Column,
} from '../../shell/components';
import RuleForm from './RuleForm';
import { useAlerts, useDeleteRule, useEvaluateNow, useRules } from './hooks';
import type { Alert, Rule } from './types';

const RULE_COLUMNS = (onEdit: (r: Rule) => void, onDelete: (r: Rule) => void): Column<Rule>[] => [
  { key: 'id', label: 'ID', type: 'number', width: 60 },
  { key: 'kind', label: 'Kind', width: 170 },
  { key: 'scope', label: 'Scope', width: 90 },
  { key: 'scope_value', label: 'Value', render: (v) => (v ? String(v) : 'all') },
  { key: 'threshold', label: 'Threshold', type: 'number', width: 110 },
  { key: 'enabled', label: 'Enabled', width: 80, render: (v) => (v ? 'yes' : 'no') },
  {
    key: 'id',
    label: 'Actions',
    width: 160,
    render: (_v, row) => (
      <span>
        <button type="button" className="sk-btn" onClick={() => onEdit(row)}>Edit</button>{' '}
        <button type="button" className="sk-btn sk-btn-danger" onClick={() => onDelete(row)}>Delete</button>
      </span>
    ),
  },
];

const ALERT_COLUMNS: Column<Alert>[] = [
  { key: 'day', label: 'Day', width: 110 },
  { key: 'kind', label: 'Kind', width: 170 },
  { key: 'scope', label: 'Scope', width: 90 },
  { key: 'scope_value', label: 'Value', render: (v) => (v ? String(v) : 'all') },
  { key: 'observed', label: 'Observed', type: 'number', width: 110 },
  { key: 'threshold', label: 'Threshold', type: 'number', width: 110 },
  { key: 'created_at', label: 'Fired', width: 110, render: (v) => <RelativeTime value={String(v)} /> },
];

export default function Page() {
  const installed = useFeatureInstalled('cost_alerts');
  const rules = useRules();
  const alerts = useAlerts();
  const del = useDeleteRule();
  const evaluate = useEvaluateNow();
  const [editing, setEditing] = useState<Rule | null>(null);
  const [creating, setCreating] = useState(false);

  if (!installed) {
    return (
      <div>
        <PageHeader title="Cost alerts" subtitle="Spend spikes, budgets and expensive queries" />
        <EmptyState title="Cost alerts are not installed" description="The cost_alerts feature is not running on this server." />
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title="Cost alerts"
        subtitle="Spend spikes, budgets and expensive queries. Evaluated hourly; one alert per rule, day and scope."
        actions={
          <button type="button" className="sk-btn" disabled={evaluate.isPending} onClick={() => evaluate.mutate()}>
            Evaluate now
          </button>
        }
      />

      <section aria-label="rules">
        <div>
          <h3>Rules</h3>
          {!editing && !creating && (
            <button type="button" className="sk-btn" onClick={() => setCreating(true)}>New rule</button>
          )}
        </div>
        {(creating || editing) && (
          <RuleForm
            key={editing?.id ?? 'new'}
            initial={editing}
            onDone={() => {
              setEditing(null);
              setCreating(false);
            }}
          />
        )}
        {rules.isLoading && <Spinner />}
        {rules.error && <ErrorState error={rules.error} onRetry={() => void rules.refetch()} />}
        {rules.data && (
          <DataTable
            columns={RULE_COLUMNS(setEditing, (r) => {
              if (window.confirm(`Delete rule ${r.id}?`)) del.mutate(r.id);
            })}
            rows={rules.data.items}
            emptyText="No rules yet"
            height={240}
          />
        )}
      </section>

      <section aria-label="alerts">
        <h3>Fired alerts</h3>
        {alerts.isLoading && <Spinner />}
        {alerts.error && <ErrorState error={alerts.error} onRetry={() => void alerts.refetch()} />}
        {alerts.data && (
          <DataTable columns={ALERT_COLUMNS} rows={alerts.data.items} emptyText="No alerts have fired" height={360} />
        )}
      </section>
    </div>
  );
}

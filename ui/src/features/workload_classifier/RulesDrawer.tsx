import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CRITICALITIES,
  MATCH_FIELDS,
  MATCH_OPS,
  type Rule,
  type RuleDraft,
  type RuleTestResult,
  TYPE_LABEL,
  WORKLOAD_TYPES,
  type WorkloadType,
  wc,
} from './api';
import { EMPTY_DRAFT, draftErrors } from './model';
import { ConfirmDialog, DataTable, Drawer, ErrorState, errorMessage, pushToast, Spinner, type Column } from '../../shell/components';

const KEY = ['workload_classifier', 'rules'];

interface Props {
  open: boolean;
  onClose: () => void;
  /** pre-filled draft for a new rule (e.g. from source discovery) */
  seed: Partial<RuleDraft> | null;
}

function toDraft(r: Rule): RuleDraft {
  return {
    priority: r.priority,
    name: r.name,
    workload_type: r.workload_type,
    match_field: r.match_field,
    match_op: r.match_op,
    pattern: r.pattern,
    enabled: r.enabled,
    criticality: r.criticality,
  };
}

const RULE_COLUMNS: Column<Rule>[] = [
  { key: 'priority', label: 'Priority', type: 'number', width: 70 },
  { key: 'name', label: 'Name' },
  { key: 'workload_type', label: 'Type', render: (v) => TYPE_LABEL[v as WorkloadType] ?? String(v) },
  { key: 'match_field', label: 'Field' },
  { key: 'match_op', label: 'Op' },
  { key: 'pattern', label: 'Pattern' },
  { key: 'criticality', label: 'Criticality' },
  { key: 'enabled', label: 'On', render: (v) => (v ? 'yes' : 'no'), width: 50 },
];

export function RulesDrawer({ open, onClose, seed }: Props) {
  const qc = useQueryClient();
  const rules = useQuery({ queryKey: KEY, queryFn: wc.rules, enabled: open });
  const [editing, setEditing] = useState<number | 'new' | null>('new');
  const [draft, setDraft] = useState<RuleDraft>(EMPTY_DRAFT);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [test, setTest] = useState({ source: '', tags: '', user: '', client_info: '' });
  const [testResult, setTestResult] = useState<RuleTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  useEffect(() => {
    if (seed) {
      setEditing('new');
      setDraft({ ...EMPTY_DRAFT, ...seed });
    }
  }, [seed]);

  const invalidate = () => qc.invalidateQueries({ queryKey: ['workload_classifier'] });

  const save = useMutation({
    mutationFn: () =>
      editing === 'new' || editing === null ? wc.createRule(draft) : wc.updateRule(editing, draft),
    onSuccess: () => {
      pushToast('Rule saved', 'success');
      setEditing(null);
      void invalidate();
    },
    onError: (e) => pushToast(`Save failed: ${errorMessage(e)}`, 'error'),
  });

  const remove = useMutation({
    mutationFn: (id: number) => wc.deleteRule(id),
    onSuccess: () => {
      pushToast('Rule deleted', 'success');
      setEditing(null);
      setConfirmDelete(false);
      void invalidate();
    },
    onError: (e) => pushToast(`Delete failed: ${errorMessage(e)}`, 'error'),
  });

  const reclassify = useMutation({
    mutationFn: () => wc.reclassify(7),
    onSuccess: (r) => pushToast(`Reclassified ${r.reclassified} queries (last ${r.days} days)`, 'success'),
    onError: (e) => pushToast(`Reclassify failed: ${errorMessage(e)}`, 'error'),
  });

  const runTest = async () => {
    setTestError(null);
    try {
      setTestResult(
        await wc.test({
          source: test.source || null,
          client_tags: test.tags
            .split(',')
            .map((t) => t.trim())
            .filter(Boolean),
          user: test.user || null,
          client_info: test.client_info || null,
        }),
      );
    } catch (e) {
      setTestError(errorMessage(e));
    }
  };

  const errors = draftErrors(draft);
  const set = <K extends keyof RuleDraft>(k: K, v: RuleDraft[K]) => setDraft((d) => ({ ...d, [k]: v }));
  const current = editing !== 'new' && editing !== null ? editing : null;

  return (
    <Drawer open={open} onClose={onClose} title="Classification rules" width={760}>
      <p className="sk-muted">
        First enabled rule by priority wins. Writes need admin rights; the API answers 403 otherwise.
      </p>

      {rules.isLoading && <Spinner label="Loading rules" />}
      {rules.error && <ErrorState error={rules.error} onRetry={() => void rules.refetch()} />}
      {rules.data && (
        <DataTable
          columns={RULE_COLUMNS}
          rows={rules.data.items}
          height={220}
          csvName="workload-rules"
          onRowClick={(r) => {
            setEditing(r.id);
            setDraft(toDraft(r));
          }}
        />
      )}

      <div className="sk-row" style={{ marginTop: 8 }}>
        <button type="button" className="sk-btn" onClick={() => { setEditing('new'); setDraft(EMPTY_DRAFT); }}>
          New rule
        </button>
        <button type="button" className="sk-btn" disabled={reclassify.isPending} onClick={() => reclassify.mutate()}>
          Reclassify last 7 days
        </button>
      </div>

      <h3>{current ? `Edit rule #${current}` : 'New rule'}</h3>
      <div className="sk-row" style={{ flexWrap: 'wrap', gap: 8 }}>
        <label>
          Priority
          <input className="sk-input" type="number" value={draft.priority} onChange={(e) => set('priority', Number(e.target.value))} />
        </label>
        <label>
          Name
          <input className="sk-input" value={draft.name} onChange={(e) => set('name', e.target.value)} />
        </label>
        <label>
          Type
          <select className="sk-input" value={draft.workload_type} onChange={(e) => set('workload_type', e.target.value as WorkloadType)}>
            {WORKLOAD_TYPES.map((t) => (
              <option key={t} value={t}>
                {TYPE_LABEL[t]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Field
          <select className="sk-input" value={draft.match_field} onChange={(e) => set('match_field', e.target.value as RuleDraft['match_field'])}>
            {MATCH_FIELDS.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </label>
        <label>
          Operator
          <select className="sk-input" value={draft.match_op} onChange={(e) => set('match_op', e.target.value as RuleDraft['match_op'])}>
            {MATCH_OPS.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        </label>
        <label>
          Criticality
          <select className="sk-input" value={draft.criticality} onChange={(e) => set('criticality', e.target.value as RuleDraft['criticality'])}>
            {CRITICALITIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label style={{ flex: '1 1 100%' }}>
          Pattern
          <input className="sk-input" style={{ width: '100%' }} value={draft.pattern} onChange={(e) => set('pattern', e.target.value)} />
        </label>
        <label>
          <input type="checkbox" checked={draft.enabled} onChange={(e) => set('enabled', e.target.checked)} /> Enabled
        </label>
      </div>
      {errors.length > 0 && (
        <ul className="sk-error">
          {errors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}
      <div className="sk-row" style={{ marginTop: 8 }}>
        <button type="button" className="sk-btn sk-btn-primary" disabled={errors.length > 0 || save.isPending} onClick={() => save.mutate()}>
          {current ? 'Save rule' : 'Create rule'}
        </button>
        {current && (
          <button type="button" className="sk-btn sk-btn-danger" onClick={() => setConfirmDelete(true)}>
            Delete
          </button>
        )}
      </div>

      <h3>Test a query</h3>
      <div className="sk-row" style={{ flexWrap: 'wrap', gap: 8 }}>
        <input className="sk-input" placeholder="source" value={test.source} onChange={(e) => setTest({ ...test, source: e.target.value })} />
        <input className="sk-input" placeholder="client tags (comma separated)" value={test.tags} onChange={(e) => setTest({ ...test, tags: e.target.value })} />
        <input className="sk-input" placeholder="user" value={test.user} onChange={(e) => setTest({ ...test, user: e.target.value })} />
        <input className="sk-input" placeholder="clientInfo" value={test.client_info} onChange={(e) => setTest({ ...test, client_info: e.target.value })} />
        <button type="button" className="sk-btn" onClick={() => void runTest()}>
          Test
        </button>
      </div>
      {testError && <div className="sk-error">{testError}</div>}
      {testResult && (
        <div className="sk-note" style={{ marginTop: 8 }}>
          <div>
            Type: <strong>{TYPE_LABEL[testResult.workload_type]}</strong> · criticality {testResult.criticality} · app{' '}
            {testResult.app_name ?? '-'}
          </div>
          <div className="sk-muted">
            {testResult.rule ? `Matched rule #${testResult.rule.id} "${testResult.rule.name}"` : 'No rule matched'}
          </div>
        </div>
      )}

      <ConfirmDialog
        open={confirmDelete}
        title="Delete rule"
        body={current ? `Delete rule #${current}? Existing classifications keep their type until reclassified.` : ''}
        confirmText="Delete"
        danger
        onCancel={() => setConfirmDelete(false)}
        onConfirm={() => {
          if (current) remove.mutate(current);
        }}
      />
    </Drawer>
  );
}

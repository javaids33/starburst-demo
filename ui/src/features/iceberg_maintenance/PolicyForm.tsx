import { useState, type FormEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { CronInput, Modal, errorMessage, pushToast } from '../../shell/components';
import { ACTIONS, ACTION_LABEL, DEFAULT_FORM, toBody, toForm, validateForm, type MaintenanceAction, type Policy, type PolicyForm as Form } from './types';
import { policiesPath, policyPath } from './api';

interface Props {
  open: boolean;
  onClose: () => void;
  /** existing policy: edit (table is fixed); absent: create */
  policy?: Policy;
  /** prefilled table for create, e.g. from the table tab */
  table?: string;
  onSaved?: (p: Policy) => void;
}

type CronKey = 'optimize_cron' | 'expire_cron' | 'orphan_cron';
const cronFieldKey = (a: MaintenanceAction): CronKey => (a === 'optimize' ? 'optimize_cron' : a === 'expire' ? 'expire_cron' : 'orphan_cron');

export function PolicyForm({ open, onClose, policy, table, onSaved }: Props) {
  const qc = useQueryClient();
  const [form, setForm] = useState<Form>(() =>
    policy ? toForm(policy) : { ...DEFAULT_FORM, table_fqn: table ?? '' },
  );
  const [localError, setLocalError] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (body: ReturnType<typeof toBody>) =>
      policy ? api.put<Policy>(policyPath(policy.id), body) : api.post<Policy>(policiesPath, body),
    onSuccess: (saved) => {
      void qc.invalidateQueries({ queryKey: ['iceberg_maintenance'] });
      pushToast(policy ? 'Policy updated' : 'Policy created', 'success');
      onSaved?.(saved);
      onClose();
    },
    onError: (e) => setLocalError(errorMessage(e)),
  });

  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm((f) => ({ ...f, [key]: value }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const problem = validateForm(form);
    setLocalError(problem);
    if (problem) return;
    save.mutate(toBody(form));
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={policy ? `Maintenance policy: ${policy.table_fqn}` : 'New maintenance policy'}
      width={640}
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onClose}>Cancel</button>
          <button type="submit" form="iceberg-maintenance-form" className="sk-btn sk-btn-primary" disabled={save.isPending}>
            {save.isPending ? 'Saving...' : 'Save'}
          </button>
        </>
      }
    >
      <form id="iceberg-maintenance-form" onSubmit={submit} className="sk-form">
        <label className="sk-field">
          <span>Table (catalog.schema.table)</span>
          <input
            className="sk-input sk-mono"
            aria-label="Table"
            value={form.table_fqn}
            disabled={!!policy}
            onChange={(e) => set('table_fqn', e.target.value)}
            placeholder="iceberg.demo.orders"
          />
        </label>

        {ACTIONS.map((action) => {
          const key = cronFieldKey(action);
          const enabled = form[key] !== '';
          return (
            <fieldset key={action} className="sk-field">
              <legend>{ACTION_LABEL[action]}</legend>
              <label>
                <input
                  type="checkbox"
                  aria-label={`Schedule ${ACTION_LABEL[action]}`}
                  checked={enabled}
                  onChange={(e) => set(key, e.target.checked ? DEFAULT_FORM[key] : '')}
                />{' '}
                Scheduled
              </label>
              {enabled && <CronInput value={form[key]} onChange={(v) => set(key, v)} />}
            </fieldset>
          );
        })}

        <label className="sk-field">
          <span>Snapshot and orphan-file retention (days)</span>
          <input
            className="sk-input"
            type="number"
            min={1}
            aria-label="Retention days"
            value={form.retention_days}
            onChange={(e) => set('retention_days', Number(e.target.value))}
          />
          <span className="sk-muted">
            Below 7 days needs an admin. The server enforces this; the job session is set accordingly.
          </span>
        </label>

        <label>
          <input type="checkbox" aria-label="Policy enabled" checked={form.enabled} onChange={(e) => set('enabled', e.target.checked)} />{' '}
          Enabled (disabling pauses every schedule)
        </label>

        {localError && <div role="alert" className="sk-error">{localError}</div>}
      </form>
    </Modal>
  );
}

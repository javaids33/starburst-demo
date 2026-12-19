import { useState, type FormEvent } from 'react';
import { KIND_HELP, KINDS, SCOPES, type Kind, type Rule, type RuleInput, type Scope } from './types';
import { useSaveRule } from './hooks';

const EMPTY: RuleInput = { scope: 'cluster', scope_value: '', kind: 'daily_budget', threshold: 10, enabled: true };

export default function RuleForm({ initial, onDone }: { initial: Rule | null; onDone: () => void }) {
  const [form, setForm] = useState<RuleInput>(
    initial ? { scope: initial.scope, scope_value: initial.scope_value, kind: initial.kind, threshold: initial.threshold, enabled: initial.enabled } : EMPTY,
  );
  const save = useSaveRule(initial?.id ?? null);
  const set = <K extends keyof RuleInput>(k: K, v: RuleInput[K]) => setForm((f) => ({ ...f, [k]: v }));
  const cluster = form.scope === 'cluster';
  const monthly = form.kind === 'monthly_budget_pct';

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const body: RuleInput = { ...form, scope_value: cluster ? '' : form.scope_value.trim(), threshold: Number(form.threshold) };
    save.mutate(body, { onSuccess: onDone });
  };

  return (
    <form onSubmit={submit} aria-label="cost alert rule form" className="sk-stack">
      <label>
        Kind
        <select className="sk-input" aria-label="rule kind" value={form.kind}
          onChange={(e) => {
            const kind = e.target.value as Kind;
            setForm((f) => ({ ...f, kind, scope: kind === 'monthly_budget_pct' ? 'team' : f.scope }));
          }}>
          {KINDS.map((k) => (
            <option key={k} value={k}>{k}</option>
          ))}
        </select>
      </label>
      <p className="sk-muted">{KIND_HELP[form.kind]}</p>
      <label>
        Scope
        <select className="sk-input" aria-label="rule scope" value={form.scope} disabled={monthly}
          onChange={(e) => set('scope', e.target.value as Scope)}>
          {SCOPES.filter((s) => !monthly || s === 'team').map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
      </label>
      {!cluster && (
        <label>
          Scope value (blank = every {form.scope})
          <input className="sk-input" aria-label="scope value" value={form.scope_value}
            onChange={(e) => set('scope_value', e.target.value)} />
        </label>
      )}
      <label>
        Threshold {form.kind === 'daily_spike' ? '(multiple)' : form.kind === 'monthly_budget_pct' ? '(percent)' : '(USD)'}
        <input className="sk-input" type="number" min={0} step="any" aria-label="threshold" value={form.threshold}
          onChange={(e) => set('threshold', Number(e.target.value))} required />
      </label>
      <label>
        <input type="checkbox" checked={form.enabled} onChange={(e) => set('enabled', e.target.checked)} /> Enabled
      </label>
      <div>
        <button type="submit" className="sk-btn" disabled={save.isPending}>
          {initial ? 'Save rule' : 'Create rule'}
        </button>
        {initial && (
          <button type="button" className="sk-btn" onClick={onDone}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

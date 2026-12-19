import { useMemo, useState } from 'react';
import { ApiError } from '../../shell/api';
import { EmptyState, ErrorState, Spinner, errorMessage, pushToast } from '../../shell/components';
import { useCatalogDefinition, useCatalogs, useConnectorTemplates, useCreateRollout } from './api';
import { DEFAULT_POLICY, changedProperties, parseProbes, validatePolicy } from './model';
import type { ConnectorField, RolloutPolicy } from './types';

const STEPS = ['Catalog', 'Properties', 'Probes', 'Thresholds', 'Review'] as const;

type Props = { onCreated: (id: number) => void; onCancel: () => void };

export default function Wizard({ onCreated, onCancel }: Props) {
  const [step, setStep] = useState(0);
  const [catalog, setCatalog] = useState<string>('');
  const [edited, setEdited] = useState<Record<string, string>>({});
  const [probeText, setProbeText] = useState(DEFAULT_POLICY.probe_sql.join('\n'));
  const [policy, setPolicy] = useState<RolloutPolicy>(DEFAULT_POLICY);
  const [note, setNote] = useState('');
  const [submitError, setSubmitError] = useState<string | null>(null);

  const cats = useCatalogs();
  const def = useCatalogDefinition(catalog || null);
  const templates = useConnectorTemplates();
  const create = useCreateRollout();

  const template = useMemo(
    () => templates.data?.items.find((t) => t.connector === def.data?.connector) ?? null,
    [templates.data, def.data],
  );
  const fields: ConnectorField[] = useMemo(() => {
    const known = template?.fields ?? [];
    const knownKeys = new Set(known.map((f) => f.key));
    const extra = Object.keys(def.data?.properties ?? {})
      .filter((k) => !knownKeys.has(k))
      .map((k) => ({ key: k, label: k, type: 'string', secret: false, required: false, default: null }));
    return [...known, ...extra];
  }, [template, def.data]);
  const secretKeys = useMemo(() => new Set(fields.filter((f) => f.secret).map((f) => f.key)), [fields]);

  const probes = parseProbes(probeText);
  const policyErrors = validatePolicy(policy);
  const catalogOptions = (cats.data?.items ?? []).filter((c) => c.managed && !c.read_only && c.desired_state === 'active');

  const currentValue = (key: string): string => {
    if (key in edited) return edited[key];
    const v = def.data?.properties?.[key];
    return v == null || typeof v === 'object' ? '' : String(v);
  };

  const changed = changedProperties(def.data?.properties ?? {}, edited, secretKeys);
  const changedKeys = Object.keys(changed);

  const canNext =
    step === 0 ? !!catalog && !!def.data : step === 3 ? policyErrors.length === 0 : step === 2 ? probes.length > 0 : true;

  const submit = async () => {
    setSubmitError(null);
    try {
      const run = await create.mutateAsync({
        catalog,
        properties: changed,
        policy: { ...policy, probe_sql: probes },
        note: note.trim() || null,
      });
      pushToast(`Rollout #${run.id} started for ${catalog}`, 'success');
      onCreated(run.id);
    } catch (e) {
      setSubmitError(e instanceof ApiError ? e.message : errorMessage(e));
    }
  };

  const shown = (n: number) => (Number.isNaN(n) ? '' : n);
  const num = (key: keyof RolloutPolicy, value: string) => setPolicy({ ...policy, [key]: value === '' ? NaN : Number(value) });

  return (
    <section aria-label="New catalog rollout" style={{ padding: 16, display: 'grid', gap: 12 }}>
      <ol style={{ display: 'flex', gap: 8, listStyle: 'none', padding: 0, margin: 0, flexWrap: 'wrap' }} aria-label="Steps">
        {STEPS.map((s, i) => (
          <li key={s} className="sk-badge" data-tone={i === step ? 'info' : i < step ? 'success' : 'muted'} aria-current={i === step ? 'step' : undefined}>
            {i + 1}. {s}
          </li>
        ))}
      </ol>

      {step === 0 && (
        <div style={{ display: 'grid', gap: 8, maxWidth: 480 }}>
          <label>
            Catalog to change
            <select aria-label="Catalog" value={catalog} onChange={(e) => { setCatalog(e.target.value); setEdited({}); }}>
              <option value="">Select a managed catalog</option>
              {catalogOptions.map((c) => (
                <option key={c.name} value={c.name}>{c.name} (v{c.current_version ?? '?'}, {c.connector ?? 'unknown'})</option>
              ))}
            </select>
          </label>
          {cats.isLoading && <Spinner />}
          {cats.error && <ErrorState error={cats.error} onRetry={() => void cats.refetch()} />}
          {cats.data && catalogOptions.length === 0 && (
            <EmptyState title="No managed catalogs" description="Only active, managed catalogs can be rolled out." />
          )}
          {def.error && <ErrorState error={def.error} />}
        </div>
      )}

      {step === 1 && (
        <div style={{ display: 'grid', gap: 8 }}>
          {!def.data && <Spinner />}
          {def.data && (
            <>
              <div style={{ color: 'var(--text-muted)' }}>
                Live version v{def.data.current_version} of <strong>{def.data.name}</strong> ({def.data.connector}). Only changed
                properties are sent; leave a secret blank to keep its stored value.
              </div>
              {fields.map((f) => (
                <label key={f.key} style={{ display: 'grid', gap: 2, maxWidth: 480 }}>
                  <span>
                    {f.label} <code style={{ color: 'var(--text-muted)' }}>{f.key}</code>
                    {f.required && ' *'}
                  </span>
                  <input
                    aria-label={f.key}
                    type={f.secret ? 'password' : 'text'}
                    value={f.secret ? (edited[f.key] ?? '') : currentValue(f.key)}
                    placeholder={f.secret ? 'unchanged (stored secret)' : undefined}
                    onChange={(e) => setEdited({ ...edited, [f.key]: e.target.value })}
                  />
                </label>
              ))}
            </>
          )}
        </div>
      )}

      {step === 2 && (
        <div style={{ display: 'grid', gap: 8, maxWidth: 640 }}>
          <label>
            Probe SQL (one statement per line; <code>{'{catalog}'}</code> is replaced with the catalog name)
            <textarea aria-label="Probe SQL" rows={5} value={probeText} onChange={(e) => setProbeText(e.target.value)} style={{ width: '100%', fontFamily: 'var(--font-mono)' }} />
          </label>
          <label style={{ maxWidth: 240 }}>
            Probe interval (seconds)
            <input aria-label="Probe interval" type="number" min={1} value={shown(policy.probe_interval_s)} onChange={(e) => num('probe_interval_s', e.target.value)} />
          </label>
          <div style={{ color: 'var(--text-muted)' }}>
            Probes run against the canary before promotion and against the live catalog while watching. A failing probe always rolls back.
          </div>
        </div>
      )}

      {step === 3 && (
        <div style={{ display: 'grid', gap: 8, maxWidth: 480 }}>
          <label>
            Watch window (minutes)
            <input aria-label="Watch minutes" type="number" min={0} value={shown(policy.watch_minutes)} onChange={(e) => num('watch_minutes', e.target.value)} />
          </label>
          <label>
            Max error rate (0 to 1)
            <input aria-label="Max error rate" type="number" min={0} max={1} step={0.01} value={shown(policy.max_error_rate)} onChange={(e) => num('max_error_rate', e.target.value)} />
          </label>
          <label>
            Max p95 wall ratio (x baseline)
            <input aria-label="Max p95 ratio" type="number" min={0} step={0.1} value={shown(policy.max_p95_wall_ratio)} onChange={(e) => num('max_p95_wall_ratio', e.target.value)} />
          </label>
          <label>
            Min samples per window
            <input aria-label="Min samples" type="number" min={0} value={shown(policy.min_samples)} onChange={(e) => num('min_samples', e.target.value)} />
          </label>
          {policyErrors.map((m) => (
            <div key={m} role="alert" style={{ color: 'var(--danger)' }}>{m}</div>
          ))}
        </div>
      )}

      {step === 4 && (
        <div style={{ display: 'grid', gap: 8 }}>
          <div>
            <strong>{catalog}</strong>: v{def.data?.current_version} to canary, then promote.
          </div>
          {changedKeys.length === 0 ? (
            <div role="alert" style={{ color: 'var(--danger)' }}>No property changes. Edit at least one property to start a rollout.</div>
          ) : (
            <table aria-label="Property changes">
              <thead><tr><th align="left">Property</th><th align="left">Before</th><th align="left">After</th></tr></thead>
              <tbody>
                {changedKeys.map((k) => (
                  <tr key={k}>
                    <td><code>{k}</code></td>
                    <td>{secretKeys.has(k) ? '****' : String(def.data?.properties?.[k] ?? '(unset)')}</td>
                    <td>{secretKeys.has(k) ? '****' : changed[k]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div>Probes: {probes.length}; watch {policy.watch_minutes} min; max error rate {policy.max_error_rate}; max p95 ratio {policy.max_p95_wall_ratio}x.</div>
          <label style={{ maxWidth: 480 }}>
            Note (optional)
            <input aria-label="Note" value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
          {submitError && <div role="alert" style={{ color: 'var(--danger)' }}>{submitError}</div>}
        </div>
      )}

      <div style={{ display: 'flex', gap: 8, justifyContent: 'space-between' }}>
        <button type="button" className="sk-btn" onClick={onCancel}>Cancel</button>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="sk-btn" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</button>
          {step < STEPS.length - 1 ? (
            <button type="button" className="sk-btn" disabled={!canNext} onClick={() => setStep(step + 1)}>Next</button>
          ) : (
            <button type="button" className="sk-btn sk-btn-primary" disabled={create.isPending || policyErrors.length > 0 || changedKeys.length === 0} onClick={() => void submit()}>
              {create.isPending ? 'Starting...' : 'Start rollout'}
            </button>
          )}
        </div>
      </div>
    </section>
  );
}

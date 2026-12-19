import { useState, type FormEvent } from 'react';
import { errorMessage } from '../../shell/components';
import { useStoreSecrets } from './model';

/** Collects values for blocked items. Values stay in component state only until stored. */
export function SecretsForm({ planId, refs }: { planId: string; refs: string[] }) {
  const [values, setValues] = useState<Record<string, string>>({});
  const store = useStoreSecrets(planId);
  const filled = refs.filter((r) => (values[r] ?? '') !== '');

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (filled.length === 0) return;
    const body = Object.fromEntries(filled.map((r) => [r, values[r]]));
    store.mutate(body, { onSuccess: () => setValues({}) });
  };

  return (
    <form className="bi-card bi-secrets" aria-label="Missing secrets" onSubmit={submit}>
      <h3>Secrets needed</h3>
      <p className="bi-hint">
        These items are blocked until their secrets are supplied. Values are stored server-side and never shown again.
      </p>
      {refs.map((ref) => (
        <label key={ref} className="bi-field">
          <span className="bi-mono">{ref}</span>
          <input
            type="password"
            autoComplete="new-password"
            aria-label={`secret ${ref}`}
            value={values[ref] ?? ''}
            onChange={(e) => setValues((v) => ({ ...v, [ref]: e.target.value }))}
          />
        </label>
      ))}
      <div className="bi-row">
        <button type="submit" className="sk-btn" disabled={store.isPending || filled.length === 0}>
          Store secrets
        </button>
      </div>
      {store.isError && (
        <p className="bi-error" role="alert">
          {errorMessage(store.error)}
        </p>
      )}
      {store.isSuccess && !store.isPending && <p role="status">Secrets stored.</p>}
    </form>
  );
}

import { useState, type FormEvent } from 'react';
import { ApiError } from '../../shell/api';
import { Modal, errorMessage, useToast } from '../../shell/components';
import { KINDS, useEnvWrite, validateEnv, type EnvKind, type Environment } from './model';

interface Props {
  env: Environment | null;
  onClose: () => void;
}

export function EnvForm({ env, onClose }: Props) {
  const writes = useEnvWrite();
  const toast = useToast();
  const [name, setName] = useState(env?.name ?? '');
  const [kind, setKind] = useState<EnvKind>(env?.kind ?? 'uat');
  const [trinoUrl, setTrinoUrl] = useState(env?.trino_url ?? '');
  const [apiUrl, setApiUrl] = useState(env?.api_url ?? '');
  const [tokenEnv, setTokenEnv] = useState(env?.token_env ?? '');
  const [airGapped, setAirGapped] = useState(env?.air_gapped ?? false);
  const [color, setColor] = useState(env?.color ?? '');
  const [errors, setErrors] = useState<string[]>([]);

  const busy = writes.create.isPending || writes.update.isPending;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const body = {
      kind,
      trino_url: trinoUrl.trim(),
      api_url: apiUrl.trim() || null,
      token_env: tokenEnv.trim() || null,
      air_gapped: airGapped,
      color: color.trim() || null,
    };
    const errs = validateEnv({ name: env ? undefined : name.trim(), ...body });
    setErrors(errs);
    if (errs.length) return;
    try {
      if (env) {
        await writes.update.mutateAsync({ name: env.name, body });
        toast.success(`Saved ${env.name}`);
      } else {
        await writes.create.mutateAsync({ name: name.trim(), ...body });
        toast.success(`Created ${name.trim()}`);
      }
      onClose();
    } catch (err) {
      const msg = err instanceof ApiError && err.status === 403 ? 'Only admins can change environments.' : errorMessage(err);
      setErrors([msg]);
    }
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={env ? `Edit ${env.name}` : 'New environment'}
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" form="env-form" className="sk-btn sk-btn-primary" disabled={busy}>
            {env ? 'Save' : 'Create'}
          </button>
        </>
      }
    >
      <form id="env-form" onSubmit={submit} className="env-form">
        <label>
          Name
          <input
            aria-label="Name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            disabled={!!env}
            placeholder="uat"
            autoComplete="off"
          />
        </label>
        <label>
          Kind
          <select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as EnvKind)}>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <label>
          Trino URL
          <input aria-label="Trino URL" value={trinoUrl} onChange={(e) => setTrinoUrl(e.target.value)} placeholder="https://trino.uat.example.com" />
        </label>
        <label>
          API URL (optional)
          <input aria-label="API URL" value={apiUrl} onChange={(e) => setApiUrl(e.target.value)} placeholder="https://starkey.uat.example.com" />
        </label>
        <label>
          Token env var (optional)
          <input
            aria-label="Token env var"
            value={tokenEnv}
            onChange={(e) => setTokenEnv(e.target.value)}
            placeholder="STARKEY_UAT_TOKEN"
            autoComplete="off"
          />
          <span className="env-hint">The name of an environment variable holding the token. Never paste the token itself.</span>
        </label>
        <label>
          Color (optional)
          <input aria-label="Color" value={color} onChange={(e) => setColor(e.target.value)} placeholder="#3b82f6" />
        </label>
        <label className="env-check">
          <input type="checkbox" checked={airGapped} onChange={(e) => setAirGapped(e.target.checked)} />
          Air-gapped (no remote ping)
        </label>
        {errors.length > 0 && (
          <ul className="env-errors" role="alert">
            {errors.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        )}
      </form>
    </Modal>
  );
}

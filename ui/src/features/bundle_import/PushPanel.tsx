import { useState } from 'react';
import { ErrorState, Spinner, errorMessage } from '../../shell/components';
import { useEnvNames, useExportList, usePush } from './model';

/** Sends a recorded export to a remote environment, which creates a plan there. */
export function PushPanel() {
  const envs = useEnvNames();
  const exports = useExportList();
  const push = usePush();
  const [exportId, setExportId] = useState('');
  const [env, setEnv] = useState('');

  if (envs.isLoading || exports.isLoading) return <Spinner label="Loading environments" />;
  if (envs.isError) return <ErrorState error={envs.error} onRetry={() => void envs.refetch()} />;
  if (exports.isError) return <ErrorState error={exports.error} onRetry={() => void exports.refetch()} />;

  const envNames = (envs.data?.items ?? []).map((e) => e.name);
  const exportRows = exports.data?.items ?? [];

  return (
    <section className="bi-card" aria-label="Push to environment">
      <h3>Push to environment</h3>
      <div className="bi-row">
        <label className="bi-field-inline">
          Export
          <select aria-label="Export" value={exportId} onChange={(e) => setExportId(e.target.value)}>
            <option value="">Choose an export</option>
            {exportRows.map((x) => (
              <option key={x.id} value={x.id}>
                {x.created_at} {x.sha256.slice(0, 10)}
              </option>
            ))}
          </select>
        </label>
        <label className="bi-field-inline">
          Environment
          <select aria-label="Target environment" value={env} onChange={(e) => setEnv(e.target.value)}>
            <option value="">Choose an environment</option>
            {envNames.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="sk-btn"
          disabled={!exportId || !env || push.isPending}
          onClick={() => push.mutate({ export_id: exportId, env })}
        >
          Push
        </button>
      </div>
      {push.isError && (
        <p className="bi-error" role="alert">
          {errorMessage(push.error)}
        </p>
      )}
      {push.isSuccess && (
        <p role="status">
          Pushed to {env}
          {push.data?.plan_id ? ` (plan ${push.data.plan_id})` : ''}
          {push.data?.status ? `: ${push.data.status}` : ''}
        </p>
      )}
    </section>
  );
}

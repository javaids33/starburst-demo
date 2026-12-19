import { useEffect, useState } from 'react';
import { ConfirmDialog, EmptyState, ErrorState, PageHeader, Spinner, errorMessage, useToast } from '../../shell/components';
import { EnvForm } from './EnvForm';
import { useEnvironments, useEnvWrite, usePing, type Environment } from './model';

export default function EnvironmentsPage() {
  const envs = useEnvironments();
  const writes = useEnvWrite();
  const toast = useToast();
  const [editing, setEditing] = useState<Environment | 'new' | null>(null);
  const [deleting, setDeleting] = useState<Environment | null>(null);

  const items = envs.data?.items ?? [];

  const confirmDelete = async () => {
    if (!deleting) return;
    const name = deleting.name;
    try {
      await writes.remove.mutateAsync(name);
      toast.success(`Deleted ${name}`);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleting(null);
    }
  };

  return (
    <div>
      <PageHeader
        title="Environments"
        subtitle="Dev, UAT and prod registry. Ping checks the Trino endpoint and the remote API."
        actions={
          <button type="button" className="sk-btn sk-btn-primary" onClick={() => setEditing('new')}>
            New environment
          </button>
        }
      />
      {envs.isLoading && <Spinner label="Loading environments" />}
      {envs.error && <ErrorState error={envs.error} onRetry={() => void envs.refetch()} />}
      {envs.data && items.length === 0 && (
        <EmptyState title="No environments" description="Register a UAT or prod endpoint to promote bundles between environments." />
      )}
      <div className="env-grid">
        {items.map((e) => (
          <EnvCard key={e.name} env={e} onEdit={() => setEditing(e)} onDelete={() => setDeleting(e)} />
        ))}
      </div>
      {editing && <EnvForm env={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
      <ConfirmDialog
        open={!!deleting}
        title={`Delete ${deleting?.name ?? ''}`}
        body="This removes the environment from the registry. Its Trino and API endpoints are not affected."
        confirmText="Delete"
        typedName={deleting?.name}
        danger
        onConfirm={() => void confirmDelete()}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}

function EnvCard({ env, onEdit, onDelete }: { env: Environment; onEdit: () => void; onDelete: () => void }) {
  const ping = usePing(env.name);
  const { mutate } = ping;
  useEffect(() => {
    mutate();
  }, [env.name, mutate]);

  let chip: { tone: string; text: string };
  if (ping.isPending) chip = { tone: 'muted', text: 'Checking...' };
  else if (ping.error) chip = { tone: 'danger', text: 'Ping failed' };
  else if (ping.data?.ok) {
    const parts = ['Up'];
    if (ping.data.version) parts.push(`Trino ${ping.data.version}`);
    if (ping.data.features.length) parts.push(`${ping.data.features.length} features`);
    chip = { tone: 'success', text: parts.join(' · ') };
  } else if (ping.data) chip = { tone: 'danger', text: 'Down' };
  else chip = { tone: 'muted', text: 'Not checked' };

  return (
    <article className="env-card" style={env.color ? { borderTopColor: env.color } : undefined} aria-label={`Environment ${env.name}`}>
      <header className="env-card-head">
        <strong className="env-card-name">{env.name}</strong>
        <span className="sk-badge">{env.kind}</span>
        {env.is_local && <span className="sk-badge">local</span>}
        {env.air_gapped && <span className="sk-badge">air-gapped</span>}
      </header>
      <dl className="env-card-meta">
        <dt>Trino</dt>
        <dd>{env.trino_url}</dd>
        <dt>API</dt>
        <dd>{env.api_url ?? '-'}</dd>
        <dt>Token env</dt>
        <dd>{env.token_env ?? '-'}</dd>
      </dl>
      <div className="env-card-foot">
        <span className={`env-chip env-chip-${chip.tone}`} role="status" title={ping.data?.error ?? undefined}>
          {chip.text}
        </span>
        <div className="env-card-actions">
          <button type="button" className="sk-btn" onClick={() => mutate()} disabled={ping.isPending}>
            Ping
          </button>
          <button type="button" className="sk-btn" onClick={onEdit}>
            Edit
          </button>
          <button type="button" className="sk-btn" onClick={onDelete} disabled={env.is_local} title={env.is_local ? 'The local environment cannot be deleted' : undefined}>
            Delete
          </button>
        </div>
      </div>
    </article>
  );
}

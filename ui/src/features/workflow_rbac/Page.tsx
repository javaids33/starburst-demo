import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { bootstrapTeam, deleteGrant, grantError, listGrants, saveGrant, type Grant } from './api';
import { getAuthMode, isNotInstalled } from '../../shell/api';
import { EmptyState, ErrorState, PageHeader, Spinner, StatusBadge, errorMessage } from '../../shell/components/basic';
import { pushToast } from '../../shell/components/Toast';

/** Mounted at admin/workflow-permissions. Schema write grants per team and one-click team bootstrap. */
export default function Page() {
  const qc = useQueryClient();
  const grants = useQuery({ queryKey: ['workflow_rbac', 'grants'], queryFn: listGrants, retry: false });
  const [team, setTeam] = useState('');
  const [catalog, setCatalog] = useState('iceberg');
  const [schema, setSchema] = useState('');
  const [allowWrite, setAllowWrite] = useState(true);
  const [bootTeam, setBootTeam] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const refresh = () => qc.invalidateQueries({ queryKey: ['workflow_rbac', 'grants'] });
  const save = useMutation({
    mutationFn: saveGrant,
    onSuccess: () => {
      pushToast('Grant saved', 'success');
      setSchema('');
      refresh();
    },
    onError: (e) => setFormError(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: deleteGrant,
    onSuccess: () => {
      pushToast('Grant removed', 'success');
      refresh();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const boot = useMutation({
    mutationFn: (t: string) => bootstrapTeam(t),
    onSuccess: (r) => {
      pushToast(`Created ${r.catalog}.${r.schema} for ${r.team}`, 'success');
      setBootTeam('');
      refresh();
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  if (grants.error && isNotInstalled(grants.error)) {
    return (
      <EmptyState
        title="Workflow permissions are not installed"
        description="Enable the workflow_rbac feature on the control plane."
      />
    );
  }

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const err = grantError(team, catalog, schema);
    setFormError(err);
    if (err) return;
    save.mutate({
      team: team.trim(),
      catalog: catalog.trim().toLowerCase(),
      schema_name: schema.trim().toLowerCase(),
      allow_write: allowWrite,
    });
  };

  const items: Grant[] = grants.data?.items ?? [];

  return (
    <div className="wr-page" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <PageHeader
        title="Workflow permissions"
        subtitle="Team roles (viewer, editor, admin) come from Teams. Grants decide which schemas a team's workflows may write to."
      />
      {getAuthMode() === 'header' && (
        <div role="note" className="sk-banner" data-tone="warn" style={{ padding: '6px 10px', border: '1px solid var(--warn)', borderRadius: 4 }}>
          Auth mode is <b>header</b>: user identity is self-asserted, so these permissions are advisory until session
          auth is enabled.
        </div>
      )}

      <section aria-label="Bootstrap a team">
        <h3>Bootstrap a team</h3>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (bootTeam.trim()) boot.mutate(bootTeam.trim());
          }}
          style={{ display: 'flex', gap: 8 }}
        >
          <input className="sk-input" aria-label="Team to bootstrap" placeholder="Team name" value={bootTeam} onChange={(e) => setBootTeam(e.target.value)} />
          <button className="sk-btn sk-btn-primary" type="submit" disabled={!bootTeam.trim() || boot.isPending}>
            Create team schema
          </button>
        </form>
        <p style={{ color: 'var(--text-muted)' }}>Creates iceberg.team_&lt;name&gt; and grants the team write access to it.</p>
      </section>

      <section aria-label="Add grant">
        <h3>Add grant</h3>
        <form onSubmit={submit} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <input className="sk-input" aria-label="Team" placeholder="Team" value={team} onChange={(e) => setTeam(e.target.value)} />
          <input className="sk-input" aria-label="Catalog" placeholder="Catalog" value={catalog} onChange={(e) => setCatalog(e.target.value)} />
          <input className="sk-input" aria-label="Schema" placeholder="Schema or *" value={schema} onChange={(e) => setSchema(e.target.value)} />
          <label>
            <input type="checkbox" checked={allowWrite} onChange={(e) => setAllowWrite(e.target.checked)} /> Allow write
          </label>
          <button className="sk-btn sk-btn-primary" type="submit" disabled={save.isPending}>
            Save grant
          </button>
        </form>
        {formError && <p role="alert" style={{ color: 'var(--danger)' }}>{formError}</p>}
      </section>

      <section aria-label="Grants">
        <h3>Grants</h3>
        {grants.isLoading && <Spinner label="Loading grants" />}
        {grants.error && !isNotInstalled(grants.error) && <ErrorState error={grants.error} onRetry={() => grants.refetch()} />}
        {grants.data && items.length === 0 && <EmptyState title="No grants yet" description="Bootstrap a team or add a grant above." />}
        {items.length > 0 && (
          <table className="sk-grid" style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr>
                <th align="left">Team</th>
                <th align="left">Catalog</th>
                <th align="left">Schema</th>
                <th align="left">Access</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {items.map((g) => (
                <tr key={`${g.team}/${g.catalog}/${g.schema_name}`}>
                  <td>{g.team}</td>
                  <td className="sk-mono">{g.catalog}</td>
                  <td className="sk-mono">{g.schema_name}</td>
                  <td>
                    <StatusBadge state={g.allow_write ? 'ENABLED' : 'PENDING'} />{' '}
                    {g.allow_write ? 'read + write' : 'read only'}
                  </td>
                  <td align="right">
                    <button
                      className="sk-btn"
                      aria-label={`Remove grant ${g.team} ${g.catalog}.${g.schema_name}`}
                      onClick={() => remove.mutate(g)}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}

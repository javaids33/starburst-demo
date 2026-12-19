import { useState, type FormEvent } from 'react';
import { api } from '../../shell/api';
import {
  Column,
  ConfirmDialog,
  DataTable,
  Drawer,
  ErrorState,
  KeyValueList,
  Modal,
  Spinner,
  fmtUsd,
} from '../../shell/components';
import { MappingForm } from './MappingForm';
import { MappingsList } from './MappingsTab';
import { ROLES, useMembers, useTeams, useWrite, type Member, type Role, type Team } from './model';

export default function TeamsTab() {
  const teams = useTeams();
  const [selected, setSelected] = useState<Team | null>(null);
  const [editing, setEditing] = useState<Team | 'new' | null>(null);

  const columns: Column<Team>[] = [
    { key: 'name', label: 'Team' },
    { key: 'cost_center', label: 'Cost center' },
    {
      key: 'monthly_budget_usd',
      label: 'Budget / month',
      type: 'number',
      render: (v) => (v == null ? '' : fmtUsd(Number(v))),
    },
    { key: 'oncall', label: 'On-call' },
    { key: 'member_count', label: 'Members', type: 'number' },
    { key: 'mapping_count', label: 'Mappings', type: 'number' },
  ];

  return (
    <div>
      <div className="sk-table-toolbar">
        <button type="button" className="sk-btn sk-btn-primary" onClick={() => setEditing('new')}>
          New team
        </button>
      </div>
      {teams.isLoading && <Spinner label="Loading teams" />}
      {teams.error && <ErrorState error={teams.error} onRetry={() => void teams.refetch()} />}
      {teams.data && (
        <DataTable
          columns={columns}
          rows={teams.data.items}
          onRowClick={(t) => setSelected(t)}
          height={420}
          csvName="teams"
          emptyText="No teams yet"
        />
      )}
      {editing && <TeamForm team={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
      <TeamDrawer team={selected} onClose={() => setSelected(null)} onEdit={(t) => setEditing(t)} />
    </div>
  );
}

function TeamForm({ team, onClose }: { team: Team | null; onClose: () => void }) {
  const [name, setName] = useState(team?.name ?? '');
  const [costCenter, setCostCenter] = useState(team?.cost_center ?? '');
  const [budget, setBudget] = useState(team?.monthly_budget_usd != null ? String(team.monthly_budget_usd) : '');
  const [oncall, setOncall] = useState(team?.oncall ?? '');

  const save = useWrite(
    () => {
      const body = {
        name: name.trim(),
        cost_center: costCenter.trim() || null,
        monthly_budget_usd: budget.trim() === '' ? null : Number(budget),
        oncall: oncall.trim() || null,
      };
      return team ? api.patch(`/teams/${team.id}`, body) : api.post('/teams', body);
    },
    team ? 'Team updated' : 'Team created',
  );

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(undefined, { onSuccess: onClose });
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={team ? `Edit ${team.name}` : 'New team'}
      footer={
        <button type="submit" form="team-form" className="sk-btn sk-btn-primary" disabled={!name.trim() || save.isPending}>
          Save
        </button>
      }
    >
      <form id="team-form" onSubmit={submit}>
        <label>
          Name
          <input className="sk-input" value={name} onChange={(e) => setName(e.target.value)} required />
        </label>
        <label>
          Cost center
          <input className="sk-input" value={costCenter} onChange={(e) => setCostCenter(e.target.value)} />
        </label>
        <label>
          Monthly budget (USD)
          <input
            className="sk-input"
            type="number"
            min={0}
            step="0.01"
            value={budget}
            onChange={(e) => setBudget(e.target.value)}
          />
        </label>
        <label>
          On-call
          <input className="sk-input" value={oncall} onChange={(e) => setOncall(e.target.value)} />
        </label>
      </form>
    </Modal>
  );
}

function TeamDrawer({
  team,
  onClose,
  onEdit,
}: {
  team: Team | null;
  onClose: () => void;
  onEdit: (t: Team) => void;
}) {
  const [confirmDelete, setConfirmDelete] = useState(false);
  const del = useWrite(
    () => (team ? api.del(`/teams/${team.id}`) : Promise.resolve(null)),
    'Team deleted',
  );
  return (
    <Drawer open={!!team} onClose={onClose} title={team?.name ?? ''} width={640}>
      {team && (
        <div>
          <KeyValueList
            items={[
              { label: 'Cost center', value: team.cost_center ?? '-' },
              { label: 'Budget / month', value: team.monthly_budget_usd == null ? '-' : fmtUsd(team.monthly_budget_usd) },
              { label: 'On-call', value: team.oncall ?? '-' },
            ]}
          />
          <div className="sk-row">
            <button type="button" className="sk-btn" onClick={() => onEdit(team)}>
              Edit
            </button>
            {team.name !== 'Unassigned' && (
              <button type="button" className="sk-btn sk-btn-danger" onClick={() => setConfirmDelete(true)}>
                Delete
              </button>
            )}
          </div>
          <h4>Members</h4>
          <MembersSection team={team.name} />
          <h4>Mappings</h4>
          <MappingForm fixedTeam={team.name} />
          <MappingsList team={team.name} />
          <ConfirmDialog
            open={confirmDelete}
            title={`Delete ${team.name}?`}
            body="Members and mappings of this team are removed. Teams referenced by governance tags cannot be deleted."
            confirmText="Delete team"
            typedName={team.name}
            danger
            onCancel={() => setConfirmDelete(false)}
            onConfirm={() => {
              setConfirmDelete(false);
              del.mutate(undefined, { onSuccess: onClose });
            }}
          />
        </div>
      )}
    </Drawer>
  );
}

function MembersSection({ team }: { team: string }) {
  const members = useMembers(team);
  const [user, setUser] = useState('');
  const [role, setRole] = useState<Role>('viewer');
  const add = useWrite(
    () => api.post('/teams/members', { team, user_name: user.trim(), role }),
    'Member saved',
  );
  const remove = useWrite(
    (m: Member) => api.del('/teams/members', { team, user: m.user_name }),
    'Member removed',
  );

  const columns: Column<Member>[] = [
    { key: 'user_name', label: 'User' },
    { key: 'role', label: 'Role' },
    {
      key: 'team',
      label: '',
      width: 90,
      render: (_v, row) => (
        <button type="button" className="sk-btn sk-btn-danger" onClick={() => remove.mutate(row)}>
          Remove
        </button>
      ),
    },
  ];

  return (
    <div>
      {members.error && <ErrorState error={members.error} />}
      {members.data && (
        <DataTable columns={columns} rows={members.data.items} height={200} csvName={`${team}-members`} emptyText="No members" />
      )}
      <form
        className="sk-row"
        onSubmit={(e) => {
          e.preventDefault();
          if (user.trim()) add.mutate(undefined, { onSuccess: () => setUser('') });
        }}
      >
        <input
          className="sk-input"
          placeholder="user name"
          aria-label="member user name"
          value={user}
          onChange={(e) => setUser(e.target.value)}
        />
        <select className="sk-input" aria-label="member role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {r}
            </option>
          ))}
        </select>
        <button type="submit" className="sk-btn" disabled={!user.trim()}>
          Add member
        </button>
      </form>
    </div>
  );
}

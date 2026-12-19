import { useState } from 'react';
import { api } from '../../shell/api';
import { Column, DataTable, ErrorState, Modal, Spinner } from '../../shell/components';
import { MappingForm } from './MappingForm';
import { useMappings, useTeams, useWrite, type Mapping } from './model';

/** Mappings table for one team (or all teams when `team` is undefined). Used by the team drawer too. */
export function MappingsList({ team }: { team?: string }) {
  const mappings = useMappings(team);
  const remove = useWrite((m: Mapping) => api.del(`/teams/mappings/${m.id}`), 'Mapping deleted');
  const columns: Column<Mapping>[] = [
    { key: 'team', label: 'Team' },
    { key: 'match_type', label: 'Match' },
    { key: 'pattern', label: 'Pattern' },
    { key: 'priority', label: 'Priority', type: 'number' },
    {
      key: 'id',
      label: '',
      width: 90,
      render: (_v, row) => (
        <button type="button" className="sk-btn sk-btn-danger" onClick={() => remove.mutate(row)}>
          Delete
        </button>
      ),
    },
  ];
  if (mappings.isLoading) return <Spinner label="Loading mappings" />;
  if (mappings.error) return <ErrorState error={mappings.error} onRetry={() => void mappings.refetch()} />;
  return (
    <DataTable
      columns={columns}
      rows={mappings.data?.items ?? []}
      height={240}
      csvName="mappings"
      emptyText="No mappings. Priority: lower number is checked first."
    />
  );
}

export default function MappingsTab() {
  const teams = useTeams();
  const [filter, setFilter] = useState('');
  const [creating, setCreating] = useState(false);
  return (
    <div>
      <div className="sk-table-toolbar sk-row">
        <select
          className="sk-input"
          aria-label="filter by team"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="">All teams</option>
          {teams.data?.items.map((t) => (
            <option key={t.id} value={t.name}>
              {t.name}
            </option>
          ))}
        </select>
        <button type="button" className="sk-btn sk-btn-primary" onClick={() => setCreating(true)}>
          New mapping
        </button>
      </div>
      <MappingsList team={filter || undefined} />
      <Modal open={creating} onClose={() => setCreating(false)} title="New mapping" width={680}>
        <MappingForm onDone={() => setCreating(false)} />
      </Modal>
    </div>
  );
}

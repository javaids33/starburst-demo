import { useState } from 'react';
import { Column, DataTable, ErrorState, Modal, Spinner, relativeTime } from '../../shell/components';
import { MappingForm, type MappingDraft } from './MappingForm';
import { SINCE_OPTIONS, useUnmapped, type Unmapped } from './model';

export default function UnmappedTab() {
  const [since, setSince] = useState<(typeof SINCE_OPTIONS)[number]>('30d');
  const [draft, setDraft] = useState<MappingDraft | null>(null);
  const unmapped = useUnmapped(since);

  const columns: Column<Unmapped>[] = [
    { key: 'user_name', label: 'User' },
    { key: 'queries', label: 'Queries', type: 'number' },
    { key: 'last_seen', label: 'Last seen', render: (v) => (v ? relativeTime(String(v)) : '') },
    { key: 'sources', label: 'Sources', render: (v) => (Array.isArray(v) ? v.join(', ') : '') },
    { key: 'groups', label: 'Groups', render: (v) => (Array.isArray(v) ? v.join(', ') : '') },
    {
      key: 'suggested',
      label: '',
      width: 110,
      render: (_v, row) => (
        <button
          type="button"
          className="sk-btn"
          onClick={() => setDraft({ match_type: 'user', pattern: row.user_name })}
        >
          Map user
        </button>
      ),
    },
  ];

  return (
    <div>
      <div className="sk-table-toolbar sk-row">
        <span className="sk-muted">Users seen in the last</span>
        <select className="sk-input" aria-label="window" value={since} onChange={(e) => setSince(e.target.value as typeof since)}>
          {SINCE_OPTIONS.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <span className="sk-muted">who resolve to Unassigned</span>
      </div>
      {unmapped.isLoading && <Spinner label="Loading users" />}
      {unmapped.error && <ErrorState error={unmapped.error} onRetry={() => void unmapped.refetch()} />}
      {unmapped.data && (
        <DataTable columns={columns} rows={unmapped.data.items} height={420} csvName="unmapped-users" emptyText="Every recent user maps to a team" />
      )}
      <Modal open={!!draft} onClose={() => setDraft(null)} title="Map user to a team" width={680}>
        {draft && <MappingForm initial={draft} onDone={() => setDraft(null)} />}
      </Modal>
    </div>
  );
}

import { DataTable, EmptyState, ErrorState, Spinner, type Column } from '../../shell/components';
import { useHistory } from './api';
import { outcomeTone, type HistoryEntry } from './model';

export default function HistoryTab({ name }: { name: string }) {
  const { data, isLoading, error, refetch } = useHistory(name);
  if (isLoading) return <Spinner label="Loading history" />;
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} />;
  const rows = data ?? [];
  if (rows.length === 0) return <EmptyState title="No history" />;

  const columns: Column<HistoryEntry>[] = [
    { key: 'ts', label: 'When', type: 'time', width: 180, render: (v) => String(v ?? '').replace('T', ' ').slice(0, 19) },
    { key: 'action', label: 'Action', width: 120 },
    { key: 'version', label: 'Version', type: 'number', width: 80, render: (v) => (v == null ? '-' : `v${String(v)}`) },
    {
      key: 'outcome',
      label: 'Outcome',
      width: 120,
      render: (v) => {
        const s = String(v ?? '');
        return (
          <span className="sk-badge" data-tone={outcomeTone(s)} data-outcome={s}>
            {s.replace('_', ' ')}
          </span>
        );
      },
    },
    { key: 'error', label: 'Error', render: (v) => (v ? String(v) : '') },
    { key: 'actor', label: 'Actor', width: 140, render: (v) => (v ? String(v) : '-') },
  ];
  return <DataTable columns={columns} rows={rows} csvName={`${name}-history`} height={320} />;
}

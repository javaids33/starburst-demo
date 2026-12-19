import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { DataTable, ErrorState, RelativeTime, Spinner, StatusBadge, type Column } from '../../shell/components';
import type { Fire, Page } from './types';

type FireRow = Fire & Record<string, unknown>;

const columns: Column<FireRow>[] = [
  { key: 'scheduled_for', label: 'Scheduled for', type: 'time', width: 170 },
  { key: 'state', label: 'State', width: 100, render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'duration_s', label: 'Duration', type: 'duration', width: 90 },
  { key: 'fired_at', label: 'Fired', width: 100, render: (v) => <RelativeTime value={v as string} /> },
  { key: 'target_run_id', label: 'Run', width: 140 },
  { key: 'reason', label: 'Reason' },
];

export function FireHistory({ scheduleId }: { scheduleId: string }) {
  const q = useQuery({
    queryKey: ['schedules', 'fires', scheduleId],
    queryFn: () => api.get<Page<Fire>>(`/schedules/schedules/${scheduleId}/fires`, { limit: 200 }),
    refetchInterval: 10_000,
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return <DataTable<FireRow> columns={columns} rows={(q.data?.items ?? []) as FireRow[]} height={420} csvName={false} emptyText="No fires yet" />;
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { pushToast } from '../../shell/components';
import { normalizeDrill, type DrillPayload, type Report, Snapshot, SnapshotSummary } from './model';

export function useReport(period: string, groupBy: string, hideInternal = true) {
  return useQuery({
    queryKey: ['chargeback', 'report', period, groupBy, hideInternal],
    queryFn: () => api.get<Report>('/chargeback/report', { period, group_by: groupBy, hide_internal: hideInternal }),
    enabled: !!period,
  });
}

export function useDrill(team: string | null, period: string) {
  return useQuery({
    queryKey: ['chargeback', 'drill', team, period],
    queryFn: async () =>
      normalizeDrill(await api.get<DrillPayload>(`/chargeback/teams/${encodeURIComponent(team ?? '')}/drill`, { period })),
    enabled: !!team,
  });
}

export function useSnapshots() {
  return useQuery({
    queryKey: ['chargeback', 'snapshots'],
    queryFn: () => api.get<{ items: SnapshotSummary[]; total: number }>('/chargeback/snapshots'),
  });
}

export function useSnapshot(id: number | null) {
  return useQuery({
    queryKey: ['chargeback', 'snapshot', id],
    queryFn: () => api.get<Snapshot>(`/chargeback/snapshots/${id}`),
    enabled: id != null,
  });
}

export function useCreateSnapshot() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (period: string) => api.post<SnapshotSummary>('/chargeback/snapshots', { period }),
    onSuccess: (snap) => {
      pushToast(`Snapshot #${snap.id} saved for ${snap.period}`, 'success');
      void qc.invalidateQueries({ queryKey: ['chargeback', 'snapshots'] });
    },
    onError: (e: Error) => pushToast(`Snapshot failed: ${e.message}`, 'error'),
  });
}

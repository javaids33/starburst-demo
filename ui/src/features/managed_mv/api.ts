import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { normalizeRefresh, type Mv, type Refresh, type Staleness } from './lib';

export type Page<T> = { items: T[]; total: number };

/** Schedule row as served by /api/v1/schedules/schedules (subset this UI uses). */
export type Schedule = {
  id: string;
  name: string;
  target_type: string;
  target_id: string;
  cron: string;
  timezone: string;
  enabled: boolean;
  misfire_policy: 'skip' | 'run_once';
  next_run_at: string | null;
  last_run_at: string | null;
  last_state?: string | null;
};

export const MVS_KEY = ['managed_mv'] as const;

export function useMvs() {
  return useQuery({
    queryKey: [...MVS_KEY, 'list'],
    queryFn: () => api.get<Page<Mv>>('/managed_mv/mvs', { deep: 'true' }),
    refetchInterval: 30_000,
    retry: false,
  });
}

export function useMv(id: number) {
  return useQuery({
    queryKey: [...MVS_KEY, 'detail', id],
    queryFn: () => api.get<Mv>(`/managed_mv/mvs/${id}`),
    enabled: Number.isInteger(id) && id > 0,
    refetchInterval: 30_000,
    retry: false,
  });
}

export function useStaleness(id: number | undefined, enabled = true) {
  return useQuery({
    queryKey: [...MVS_KEY, 'staleness', id],
    queryFn: () => api.get<Staleness>(`/managed_mv/mvs/${id}/staleness`),
    enabled: enabled && id != null,
    retry: false,
    staleTime: 30_000,
  });
}

export function useRefreshes(id: number) {
  return useQuery({
    queryKey: [...MVS_KEY, 'refreshes', id],
    queryFn: async () => {
      const r = await api.get<Page<Record<string, unknown>>>(`/managed_mv/mvs/${id}/refreshes`);
      return { items: r.items.map(normalizeRefresh), total: r.total } as Page<Refresh>;
    },
    enabled: Number.isInteger(id) && id > 0,
    retry: false,
  });
}

/** Refresh now: POST /mvs/{id}/refresh. Invalidates the MV's detail, staleness and history. */
export function useRefreshNow(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<unknown>(`/managed_mv/mvs/${id}/refresh`),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: [...MVS_KEY, 'detail', id] });
      void qc.invalidateQueries({ queryKey: [...MVS_KEY, 'staleness', id] });
      void qc.invalidateQueries({ queryKey: [...MVS_KEY, 'refreshes', id] });
    },
  });
}

/** Schedules whose target is this MV (only queried when the schedules feature is installed). */
export function useMvSchedules(id: number, enabled: boolean) {
  return useQuery({
    queryKey: ['schedules', 'mv', id],
    queryFn: () => api.get<Page<Schedule>>('/schedules/schedules', { target_type: 'mv', target_id: String(id) }),
    enabled: enabled && Number.isInteger(id) && id > 0,
    retry: false,
  });
}

export function useScheduleMutations(id: number) {
  const qc = useQueryClient();
  const refresh = () => void qc.invalidateQueries({ queryKey: ['schedules', 'mv', id] });
  return {
    create: useMutation({
      mutationFn: (body: Record<string, unknown>) => api.post<Schedule>('/schedules/schedules', body),
      onSuccess: refresh,
    }),
    update: useMutation({
      mutationFn: ({ sid, body }: { sid: string; body: Record<string, unknown> }) => api.patch<Schedule>(`/schedules/schedules/${sid}`, body),
      onSuccess: refresh,
    }),
    toggle: useMutation({
      mutationFn: (s: Schedule) => api.post<unknown>(`/schedules/schedules/${s.id}/${s.enabled ? 'pause' : 'resume'}`),
      onSuccess: refresh,
    }),
  };
}

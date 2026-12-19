import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';

export type Page<T> = { items: T[]; total: number };

export type Group = {
  id: number;
  name: string;
  target_mv_id: number;
  target_fqn: string | null;
  hold_until_fresh: boolean;
  dag_id: string | null;
  dag_name: string;
  team: string | null;
  description: string | null;
  updated_at: string;
};

export type PlanItem = { mv: string; reason: string };
export type Plan = { group_id: number; target: string; order: string[]; refresh: PlanItem[]; skipped: PlanItem[] };

export type StatusNode = {
  mv: string;
  mv_id: number;
  state: string | null;
  icon: 'ok' | 'running' | 'pending' | 'failed' | 'held' | 'skipped' | 'idle';
  parents: string[];
  is_target: boolean;
  hold_reason: string | null;
  stale?: boolean | null;
  last_refreshed_at?: string | null;
  last_refresh_state?: string | null;
  last_refresh_error?: string | null;
};
export type Status = {
  group: Group;
  run: { run_id: string; state: string; started_at: string; finished_at: string | null } | null;
  nodes: StatusNode[];
  hold_reason: string | null;
  dag_id?: string | null;
};

export const KEY = ['mv_groups'] as const;

export const useGroups = () =>
  useQuery({ queryKey: [...KEY, 'list'], queryFn: () => api.get<Page<Group>>('/mv_groups/groups'), retry: false });

export const useGroupsForMv = (mvId: number) =>
  useQuery({
    queryKey: [...KEY, 'for_mv', mvId],
    queryFn: () => api.get<Page<Group>>(`/mv_groups/groups/for_mv/${mvId}`),
    retry: false,
    refetchInterval: 15_000,
  });

export const usePlan = (id: number | null) =>
  useQuery({
    queryKey: [...KEY, 'plan', id],
    queryFn: () => api.get<Plan>(`/mv_groups/groups/${id}/plan`),
    enabled: id != null,
    retry: false,
  });

export const useStatus = (id: number | null) =>
  useQuery({
    queryKey: [...KEY, 'status', id],
    queryFn: () => api.get<Status>(`/mv_groups/groups/${id}/status`),
    enabled: id != null,
    retry: false,
    refetchInterval: 5_000,
  });

export function useCreateGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; target_mv: string; hold_until_fresh: boolean }) =>
      api.post<Group>('/mv_groups/groups', body),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

export function useDeleteGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.del(`/mv_groups/groups/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

export function useRefreshGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.post<{ run_id: string; plan: Plan }>(`/mv_groups/groups/${id}/refresh`),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

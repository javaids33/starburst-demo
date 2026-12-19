import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { CreateBody, DiffItem, Meta, Release, ReleaseList } from './types';

export const FEATURE_ID = 'releases';
const base = `/${FEATURE_ID}`;

const keys = {
  list: (state: string) => ['releases', 'list', state] as const,
  one: (id: number) => ['releases', 'one', id] as const,
  diff: (id: number) => ['releases', 'diff', id] as const,
  meta: ['releases', 'meta'] as const,
};

export function useReleases(state: string) {
  return useQuery({
    queryKey: keys.list(state),
    queryFn: () => api.get<ReleaseList>(base, { state: state || undefined, limit: 300 }),
    refetchInterval: 15000,
  });
}

export function useRelease(id: number) {
  return useQuery({
    queryKey: keys.one(id),
    queryFn: () => api.get<Release>(`${base}/${id}`),
    refetchInterval: (q) => (q.state.data?.state === 'applying' ? 2000 : false),
  });
}

export function useDiff(id: number, enabled: boolean) {
  return useQuery({
    queryKey: keys.diff(id),
    queryFn: () => api.get<{ items: DiffItem[] }>(`${base}/${id}/diff`),
    enabled,
  });
}

export function useMeta() {
  return useQuery({ queryKey: keys.meta, queryFn: () => api.get<Meta>(`${base}/meta`), staleTime: 60_000 });
}

export function useCreateRelease() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateBody) => api.post<Release>(base, body, { plan: true }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['releases'] }),
  });
}

export type ActionName = 'plan' | 'approve' | 'schedule' | 'unschedule' | 'apply' | 'rollback';

export function useReleaseAction(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ action, body }: { action: ActionName; body?: unknown }) => api.post<Release>(`${base}/${id}/${action}`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['releases'] }),
  });
}

export function useDeleteRelease(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.del<void>(`${base}/${id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['releases'] }),
  });
}

export async function exportCatalog(catalog: string, schemas: string): Promise<unknown> {
  return api.get<unknown>(`${base}/export`, { catalog, schemas: schemas || undefined });
}

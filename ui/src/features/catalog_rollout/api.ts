import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { isActive } from './model';
import type {
  CatalogDefinition,
  CatalogListResponse,
  ConnectorTemplate,
  CreateRolloutBody,
  RolloutList,
  RolloutRun,
} from './types';

export const FEATURE_ID = 'catalog_rollout';

const keys = {
  runs: ['catalog_rollout', 'runs'] as const,
  run: (id: number) => ['catalog_rollout', 'run', id] as const,
};

export function useRollouts() {
  return useQuery({
    queryKey: keys.runs,
    queryFn: () => api.get<RolloutList>(`/${FEATURE_ID}/rollouts`, { limit: 200 }),
    refetchInterval: (q) => (q.state.data?.items.some((r) => isActive(r.state)) ? 3000 : 15000),
  });
}

/** Polls every 3s while the run is active; stops once it reaches a terminal state. */
export function useRollout(id: number) {
  return useQuery({
    queryKey: keys.run(id),
    queryFn: () => api.get<RolloutRun>(`/${FEATURE_ID}/rollouts/${id}`),
    refetchInterval: (q) => (isActive(q.state.data?.state) ? 3000 : false),
  });
}

export function useCatalogs() {
  return useQuery({
    queryKey: ['catalog_rollout', 'catalogs'],
    queryFn: () => api.get<CatalogListResponse>('/catalogs_admin/catalogs'),
  });
}

export function useCatalogDefinition(name: string | null) {
  return useQuery({
    queryKey: ['catalog_rollout', 'definition', name],
    queryFn: () => api.get<CatalogDefinition>(`/catalogs_admin/catalogs/${encodeURIComponent(name ?? '')}`),
    enabled: !!name,
  });
}

export function useConnectorTemplates() {
  return useQuery({
    queryKey: ['catalog_rollout', 'connectors'],
    queryFn: () => api.get<{ items: ConnectorTemplate[] }>('/catalogs_admin/connectors'),
    staleTime: 300_000,
  });
}

export function useCreateRollout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateRolloutBody) => api.post<RolloutRun>(`/${FEATURE_ID}/rollouts`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.runs }),
  });
}

export function useRunAction(id: number, action: 'abort' | 'rollback') {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<RolloutRun>(`/${FEATURE_ID}/rollouts/${id}/${action}`),
    onSuccess: (run) => {
      qc.setQueryData(keys.run(id), run);
      void qc.invalidateQueries({ queryKey: keys.runs });
    },
  });
}

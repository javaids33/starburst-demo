import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import type { MaintenanceResult, Page, Policy } from './types';

const BASE = '/iceberg_maintenance';

export const policiesKey = (table?: string) => ['iceberg_maintenance', 'policies', table ?? ''] as const;
export const resultsKey = (table?: string, policyId?: string) =>
  ['iceberg_maintenance', 'results', table ?? '', policyId ?? ''] as const;

export function usePolicies(table?: string) {
  return useQuery({
    queryKey: policiesKey(table),
    queryFn: () => api.get<Page<Policy>>(`${BASE}/policies`, table ? { table } : undefined),
    retry: false,
  });
}

export function useResults(opts: { table?: string; policyId?: string; limit?: number }) {
  return useQuery({
    queryKey: resultsKey(opts.table, opts.policyId),
    queryFn: () =>
      api.get<Page<MaintenanceResult>>(`${BASE}/results`, {
        table: opts.table,
        policy_id: opts.policyId,
        limit: opts.limit ?? 100,
      }),
    retry: false,
  });
}

export const policyPath = (id: string) => `${BASE}/policies/${id}`;
export const policiesPath = `${BASE}/policies`;

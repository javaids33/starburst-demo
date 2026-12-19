import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export const RANGES = ['1h', '24h', '7d'] as const;
export type Range = (typeof RANGES)[number];

export const REFRESH_MS = 30_000;

export interface OverviewKpis {
  queries: number;
  failed: number;
  failure_rate: number | null;
  p50_wall_s: number | null;
  p95_wall_s: number | null;
  active_users: number;
}

export interface HourlyPoint {
  bucket: string;
  total: number;
  failed: number;
  by_state: Record<string, number>;
}

export interface TopError {
  error_code: string;
  error_type: string;
  count: number;
}

export interface TopUser {
  user_name: string;
  cpu_s: number;
  queries: number;
}

export interface TopSource {
  source: string;
  queries: number;
  failed: number;
}

export interface RecentFailure {
  query_id: string;
  user_name: string | null;
  source: string | null;
  error_code: string | null;
  failure_message: string | null;
  end_time: string | null;
  wall_s: number | null;
  sql: string | null;
}

export interface Overview {
  since: string;
  from: string;
  to: string;
  kpis: OverviewKpis;
  queries_per_hour: HourlyPoint[];
  top_error_codes: TopError[];
  top_users: TopUser[];
  top_sources: TopSource[];
  recent_failures: RecentFailure[];
}

export function useOverview(range: Range, excludePlatform = true) {
  return useQuery({
    queryKey: ['obs_dashboard', 'overview', range, excludePlatform],
    queryFn: () => api.get<Overview>('/obs_dashboard/overview', { since: range, exclude_platform: String(excludePlatform) }),
    refetchInterval: REFRESH_MS,
  });
}

/** Accepts either a bare array or an {items} envelope (list endpoints differ). */
export function itemsOf<T>(data: unknown): T[] {
  if (Array.isArray(data)) return data as T[];
  if (data && typeof data === 'object' && 'items' in data && Array.isArray((data as { items: unknown }).items)) {
    return (data as { items: T[] }).items;
  }
  return [];
}

/** Total from an envelope when present, else the item count. */
export function totalOf(data: unknown): number {
  if (data && typeof data === 'object' && 'total' in data && typeof (data as { total: unknown }).total === 'number') {
    return (data as { total: number }).total;
  }
  return itemsOf(data).length;
}

/** cluster_overview summary, shared by the Running-now tile and the Cluster panel (fetched only when installed). */
export function useClusterSummary(enabled: boolean) {
  return useQuery({
    queryKey: ['obs_dashboard', 'cluster_summary'],
    queryFn: () => api.get<Record<string, unknown>>('/cluster_overview/summary'),
    enabled,
    refetchInterval: REFRESH_MS,
    retry: false,
  });
}

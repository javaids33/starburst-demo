import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export interface UserRow {
  user: string;
  queries: number;
  cpu_s: number;
  wall_s: number;
  scan_bytes: number;
  failure_rate: number;
  last_seen: string | null;
  top_source: string | null;
  workload_type?: string | null;
}
export interface UserProfile {
  user: string;
  days: number;
  totals: { queries: number; cpu_s: number; wall_s: number; scan_bytes: number; failed: number; failure_rate: number; last_seen: string | null };
  daily: { day: string; queries: number; failed: number; cpu_s: number; wall_s: number }[];
  heatmap: number[][];
  sources: { source: string; queries: number }[];
  top_fingerprints: { fingerprint: string; count: number; p50_wall_s: number; p95_wall_s: number; cpu_s: number; sample_sql: string }[];
  top_tables: { fqn: string; queries: number }[];
  top_errors: { error_code: string; count: number; sample_message: string | null }[];
  p95_queued_s: number;
  p95_peak_memory_bytes: number;
  cost_usd: number | null;
  workload_mix: { workload_type: string; queries: number }[] | null;
}
export interface Recurring {
  fingerprint: string;
  sample_sql: string;
  runs: number;
  active_days: number;
  last_run: string | null;
  median_hour: number;
  avg_wall_s: number;
  cpu_s_total: number;
  daily: boolean;
  series: number[];
  suggested_cron: string;
}
interface Page<T> {
  items: T[];
  total: number;
}

export const useUsers = (days: number, q: string) =>
  useQuery({
    queryKey: ['user_profile', 'users', days, q],
    queryFn: () => api.get<Page<UserRow>>('/user_profile/users', { since: `${days}d`, q: q || undefined }),
  });
export const useProfile = (user: string, days: number) =>
  useQuery({
    queryKey: ['user_profile', 'profile', user, days],
    queryFn: () => api.get<UserProfile>(`/user_profile/users/${encodeURIComponent(user)}/profile`, { days }),
  });
export const useMyRecurring = (days: number) =>
  useQuery({
    queryKey: ['user_profile', 'mine', days],
    queryFn: () => api.get<Page<Recurring>>('/user_profile/me/recurring', { days }),
  });

export const editorLink = (sql: string) => `/query?sql=${encodeURIComponent(sql)}`;
export const checkLink = (fingerprint: string) => `/checks/from-query?fingerprint=${encodeURIComponent(fingerprint)}`;

import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export interface Page<T> {
  items: T[];
  total: number;
}
export interface Sla {
  id: number;
  fqn: string;
  kind: 'daily_by' | 'max_age';
  deadline_time: string | null;
  tz: string;
  max_age_minutes: number | null;
  grace_minutes: number;
  owner: string | null;
  enabled: boolean;
}
export interface SlaStatus {
  fqn: string;
  state: 'ok' | 'at_risk' | 'breached' | 'unknown';
  last_updated_at: string | null;
  due_at: string | null;
  evaluated_at: string | null;
  breached_since: string | null;
}
export interface Breach {
  id: number;
  sla_id: number;
  fqn: string;
  due_at: string | null;
  detected_at: string;
  resolved_at: string | null;
}
export interface Check {
  id: number;
  fqn: string;
  name: string;
  kind: string;
  params: Record<string, unknown>;
  sql: string | null;
  trigger_on_write: boolean;
  severity: string;
  owner: string | null;
  enabled: boolean;
  cron?: string | null;
  last_status?: string | null;
  last_run_at?: string | null;
}
export interface CheckRun {
  id: number;
  check_id: number;
  started_at: string;
  duration_ms: number | null;
  status: 'pass' | 'fail' | 'error';
  observed_value: number | null;
  message: string | null;
}
export interface CheckSummary {
  fqn: string;
  checks: number;
  last_status: string | null;
  pass_rate_30d: number | null;
  failing: number;
}
export interface Health {
  fqn: string;
  computed_at: string;
  score: number;
  freshness_score: number;
  quality_score: number;
  reliability_score: number;
  usage_weight: number;
  flags: string[];
  details?: Record<string, unknown>;
}
export interface TopTable {
  fqn: string;
  queries: number;
  distinct_users: number;
  bytes_read: number;
}
export interface Incident {
  id: number;
  kind: string;
  fqn: string | null;
  severity: string;
  status: string;
  title?: string | null;
  detail?: Record<string, unknown> | null;
  last_seen_at: string;
}
export interface ProductSummary {
  id: number;
  name: string;
  description: string | null;
  owner: string | null;
  tag: string | null;
  member_count: number;
}
export interface Product extends Omit<ProductSummary, 'member_count'> {
  members: string[];
}
export interface ProductHealth {
  score: number | null;
  worst: { fqn: string; score: number } | null;
  members: number | { fqn: string; score: number; usage_weight?: number }[];
}
export interface Impact {
  root: string;
  downstream: { fqn: string; kind: string; distance: number; owner: string | null; team: string | null; queries_7d: number; last_read: string | null }[];
  consumers: { name: string; kind: string; owner: string | null; url?: string | null; last_seen: string | null; matched_by: string[] | string | null; discovered?: boolean }[];
  owners: string[];
}

const useApi = <T,>(key: unknown[], path: string, params?: Record<string, string | number | boolean | undefined>, enabled = true) =>
  useQuery({ queryKey: ['reliability', ...key], queryFn: () => api.get<T>(path, params), enabled, retry: false });

export const useSlas = (on = true) => useApi<Page<Sla>>(['slas'], '/freshness_sla/slas', undefined, on);
export const useSlaStatus = (on = true) => useApi<Page<SlaStatus>>(['sla-status'], '/freshness_sla/status', undefined, on);
export const useBreaches = (open_only: boolean, fqn?: string, on = true) =>
  useApi<Page<Breach>>(['breaches', open_only, fqn], '/freshness_sla/breaches', { open_only, fqn }, on);
export const useChecks = (fqn?: string, on = true) => useApi<Page<Check>>(['checks', fqn], '/quality_checks/checks', { fqn, limit: 500 }, on);
export const useCheckSummary = (fqn?: string, on = true) => useApi<Page<CheckSummary>>(['check-summary', fqn], '/quality_checks/summary', { fqn }, on);
export const useCheckRuns = (id: number | null, on = true) =>
  useApi<Page<CheckRun>>(['check-runs', id], `/quality_checks/checks/${id}/runs`, { limit: 30 }, on && id != null);
export const useLeaderboard = (worst: boolean, on = true) =>
  useApi<Page<Health>>(['leaderboard', worst], '/health_score/leaderboard', { worst, limit: 200 }, on);
export const useTopUsage = (on = true) => useApi<Page<TopTable>>(['top'], '/usage/tables/top', { by: 'queries', since: '30d', limit: 50 }, on);
export const useActiveIncidents = (on = true) => useApi<Page<Incident>>(['incidents'], '/incidents', { status: 'active', limit: 50 }, on);
export const useProducts = (on = true) => useApi<Page<ProductSummary>>(['products'], '/usage/products', undefined, on);
export const useProduct = (id: number | null) => useApi<Product>(['product', id], `/usage/products/${id}`, undefined, id != null);
export const useProductHealth = (id: number | null, on = true) =>
  useApi<ProductHealth>(['product-health', id], `/health_score/products/${id}`, undefined, id != null && on);
export const useTableHealth = (fqn: string, on = true) => useApi<Health>(['table-health', fqn], `/health_score/tables/${fqn}`, undefined, on);
export const useImpact = (fqn: string, on = true) => useApi<Impact>(['impact', fqn], `/impact_analysis/${fqn}`, { depth: 5 }, on);

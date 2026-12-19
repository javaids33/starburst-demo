export interface Sub {
  id: number;
  subject_fqn: string;
  subscriber: string;
  channel_id: number | null;
  include_upstream: boolean;
  kinds: string[];
  min_severity: 'info' | 'warning' | 'critical';
  created_at: string;
}

export interface ListResponse<T> {
  items: T[];
  total: number;
}

export const KINDS = [
  'write_failed', 'run_failed', 'refresh_failed', 'sla_breach', 'quality_fail', 'cluster_down',
  'schedule_paused', 'anomaly', 'cost', 'workload_impact', 'sensitive_exposure',
] as const;

export const SUBS_KEY = ['subscriptions'] as const;

export function fqnOf(t: { catalog: string; schema: string; table: string }): string {
  return `${t.catalog}.${t.schema}.${t.table}`.toLowerCase();
}

export function describeSub(s: Pick<Sub, 'include_upstream' | 'kinds' | 'min_severity'>): string {
  const scope = s.include_upstream ? 'this table and upstream failures' : 'this table only';
  const kinds = s.kinds.length ? s.kinds.join(', ') : 'all kinds';
  return `${scope}; ${kinds}; severity >= ${s.min_severity}`;
}

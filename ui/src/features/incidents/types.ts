export type Severity = 'info' | 'warning' | 'critical';
export type IncidentStatus = 'open' | 'ack' | 'resolved';

export interface Incident extends Record<string, unknown> {
  id: number;
  fqn: string | null;
  kind: string;
  severity: Severity;
  title: string;
  detail: Record<string, unknown>;
  dedup_key: string;
  status: IncidentStatus;
  source_feature: string | null;
  opened_at: string;
  last_seen_at: string;
  count: number;
  acked_by: string | null;
  resolved_at: string | null;
  resolution: string | null;
  related?: { id: number; kind: string; title: string; fqn: string | null }[];
  impact?: { fqn: string; kind?: string; distance?: number }[];
}

export interface IncidentList {
  items: Incident[];
  total: number;
}

export const KINDS = [
  'write_failed', 'run_failed', 'refresh_failed', 'sla_breach', 'quality_fail', 'cluster_down',
  'schedule_paused', 'anomaly', 'cost', 'workload_impact', 'sensitive_exposure',
] as const;

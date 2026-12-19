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

export interface IncidentRow extends Incident {
  team: string;
  noise: boolean;
}

export interface IncidentListResponse extends IncidentList {
  items: IncidentRow[];
  noise_hidden: number;
  show_noise: boolean;
}

export interface Bucket {
  incidents: number;
  occurrences: number;
  open: number;
  critical: number;
  last_seen_at: string | null;
}
export type KindBucket = Bucket & { kind: string };
export type ObjectBucket = Bucket & { object: string };
export type TeamBucket = Bucket & { team: string };
export type SeverityBucket = Bucket & { severity: string };
export type StatusBucket = Bucket & { status: string };

export interface IncidentSummary {
  kind: KindBucket[];
  object: ObjectBucket[];
  team: TeamBucket[];
  severity: SeverityBucket[];
  status: StatusBucket[];
  object_level: 'table' | 'schema' | 'catalog';
  totals: { incidents: number; occurrences: number; open: number; critical: number; noise_hidden: number; show_noise: boolean };
}

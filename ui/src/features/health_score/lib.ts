export interface HealthSnapshot {
  fqn: string;
  computed_at: string;
  score: number;
  freshness_score: number;
  quality_score: number;
  reliability_score: number;
  usage_weight: number;
  flags: string[];
  details?: HealthDetails;
}

export interface HealthDetails {
  sla_state?: string | null;
  checks?: number;
  pass_rate?: number | null;
  writes_7d?: number;
  failed_writes_7d?: number;
  open_incident?: boolean;
  upstream_breached?: string[];
  held?: boolean;
  weights?: Record<string, number>;
}
export type Tone = 'success' | 'warn' | 'danger';

/** >= 90 healthy, >= 70 watch, below that unhealthy. */
export function scoreTone(score: number): Tone {
  if (score >= 90) return 'success';
  if (score >= 70) return 'warn';
  return 'danger';
}

export const tableFqn = (t: { catalog: string; schema: string; table: string }) =>
  `${t.catalog}.${t.schema}.${t.table}`.toLowerCase();

export function describeScore(s: HealthSnapshot): string {
  const parts = [
    `freshness ${Math.round(s.freshness_score)}`,
    `quality ${Math.round(s.quality_score)}`,
    `reliability ${Math.round(s.reliability_score)}`,
  ];
  return s.flags.length ? `${parts.join(', ')} (${s.flags.join(', ')})` : parts.join(', ');
}

export const FLAG_HELP: Record<string, string> = {
  no_sla: 'No freshness SLA is defined, so freshness is neutral (70)',
  freshness_unknown: 'SLA state not evaluated yet',
  no_checks: 'No quality checks, so quality is neutral (70)',
  no_check_runs: 'Checks exist but none has run yet',
  open_incident: 'An open incident on this table (-20 reliability)',
  write_failures: 'Failed writes in the last 7 days',
  upstream_breached: 'A direct upstream table has a breached freshness SLA (freshness capped at 60)',
  held_by_upstream: 'A running DAG node producing this table is held by an upstream failure (freshness capped at 60, -15 reliability)',
};

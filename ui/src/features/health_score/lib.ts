export interface HealthSnapshot {
  fqn: string;
  computed_at: string;
  score: number;
  freshness_score: number;
  quality_score: number;
  reliability_score: number;
  usage_weight: number;
  flags: string[];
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

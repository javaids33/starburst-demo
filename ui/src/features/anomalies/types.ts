export const CAUSES = ['queueing', 'plan_change', 'data_growth', 'planning_slow', 'connector_latency', 'unknown'] as const;

export type Anomaly = {
  id: number;
  query_id: string;
  fingerprint: string;
  user_name: string | null;
  direction: 'slower' | 'faster';
  wall_s: number;
  baseline_median: number;
  ratio: number;
  zscore: number;
  cause: string;
  cause_details: { primary?: string; matches?: Record<string, unknown>[] } & Record<string, unknown>;
  severity: 'low' | 'medium' | 'high';
  detected_at: string;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
};
export interface AnomalyList {
  items: Anomaly[];
  total: number;
}
export interface Baseline {
  fingerprint: string;
  n: number;
  median_wall: number | null;
  mad_wall: number | null;
  p95_wall: number | null;
}
export interface RunPoint {
  query_id: string;
  end_time: string | null;
  wall_s: number | null;
  state: string;
}
export interface AnomalyDetail {
  anomaly: Anomaly;
  baseline: Baseline | null;
  runs: RunPoint[];
}

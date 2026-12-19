import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export const WINDOWS = ['1h', '24h', '7d'] as const;
export type WorkflowWindow = (typeof WINDOWS)[number];

export const REFRESH_MS = 15_000;

export interface RunTotals {
  runs: number;
  by_state: Record<string, number>;
  failed: number;
  failure_rate: number | null;
  held: number;
}

export interface KindTotals {
  runs: number;
  by_state: Record<string, number>;
}

export interface HourlyRuns {
  bucket: string;
  total: number;
  by_state: Record<string, number>;
}

export interface FailingJob {
  job_id: string;
  job_name: string;
  runs: number;
  failed: number;
  last_error: string | null;
  last_failed_at: string | null;
}

export interface JobDuration {
  job_id: string;
  job_name: string;
  runs: number;
  p50_s: number | null;
  p95_s: number | null;
}

export interface HeldWorkflow {
  dag_id: string;
  dag_name: string;
  held_runs: number;
  held_nodes: number;
  last_started_at: string | null;
  latest_run_id: string | null;
}

export interface HeldNode {
  run_id: string;
  dag_id: string;
  dag_name: string;
  node_key: string;
  job_name: string | null;
  hold_reason: string | null;
  started_at: string | null;
  run_started_at: string | null;
}

export interface ScheduleMiss {
  schedule_id: string;
  schedule_name: string;
  target_type: string;
  target_name: string;
  misses: number;
  last_scheduled_for: string | null;
}

export interface WorkflowCost {
  kind: 'job' | 'dag';
  id: string;
  name: string;
  runs: number;
  failed: number;
  queries: number;
  cpu_s: number;
  physical_input_bytes: number;
  written_bytes: number;
  cost_usd: number | null;
}

export interface WorkflowSummary {
  window: string;
  from: string;
  to: string;
  totals: RunTotals;
  by_kind: { jobs: KindTotals; dags: KindTotals };
  hourly: HourlyRuns[];
  failing_jobs: FailingJob[];
  job_durations: JobDuration[];
  held_workflows: HeldWorkflow[];
  held_nodes: HeldNode[];
  schedule_misses: { available: boolean; items: ScheduleMiss[] };
  cost_available: boolean;
  workflows: WorkflowCost[];
}

export function useWorkflowSummary(window: WorkflowWindow) {
  return useQuery({
    queryKey: ['workflow_dashboard', 'summary', window],
    queryFn: () => api.get<WorkflowSummary>('/workflow_dashboard/summary', { window }),
    refetchInterval: REFRESH_MS,
    retry: false,
  });
}

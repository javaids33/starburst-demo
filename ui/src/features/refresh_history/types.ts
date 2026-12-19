export type HistoryJob = {
  kind: 'job' | 'mv' | 'dag' | 'external';
  name: string;
  target_fqn: string | null;
  last_status: string;
  last_run_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  p50_duration_s: number | null;
  p95_duration_s: number | null;
  success_rate_7d: number | null;
  runs_7d: number;
  consecutive_failures: number;
  recent_durations: number[];
  next_run: string | null;
};

export type HistoryRun = {
  kind: string;
  name: string;
  target_fqn: string | null;
  trigger: string | null;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  duration_s: number | null;
  rows_written: number | null;
  error: string | null;
  query_ids: string[];
};

export interface Listing<T> {
  items: T[];
  total: number;
}

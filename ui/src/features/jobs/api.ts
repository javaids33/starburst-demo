import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';

/** Shapes follow the jobs_api contract (docs/features/jobs_api.md). Row types are aliases so they satisfy DataTable's Row. */
export type Page<T> = { items: T[]; total: number };
export type ParamMap = Record<string, string>;

export type SqlStatement = { kind: 'sql'; sql: string };
export type ActionStatement = { kind: 'action'; action: string; args: Record<string, unknown> };
export type Statement = SqlStatement | ActionStatement;

export type Job = {
  id: string;
  name: string;
  owner: string | null;
  team: string | null;
  description: string | null;
  enabled: boolean;
  retries: number;
  retry_backoff_s: number;
  timeout_s: number;
  catalog: string | null;
  schema_name: string | null;
  current_version: number;
  template_id?: string | null;
  labels?: Record<string, string>;
  generated: boolean;
  generated_by?: string | null;
  created_at: string;
  /** Not pinned by the contract: shown in the list when the API provides it. */
  last_run_state?: string | null;
};

export type JobVersion = {
  job_id: string;
  version: number;
  statements: Statement[];
  params: ParamMap;
  session: ParamMap;
  created_by: string | null;
  created_at: string;
};

export type JobSpec = {
  name: string;
  owner: string | null;
  team: string | null;
  description: string | null;
  enabled: boolean;
  retries: number;
  retry_backoff_s: number;
  timeout_s: number;
  catalog: string | null;
  schema_name: string | null;
  labels: Record<string, string>;
  statements: Statement[];
  params: ParamMap;
  session: ParamMap;
};

export type Run = {
  run_id?: string;
  id?: string;
  job_id: string;
  job_name: string;
  team: string | null;
  generated: boolean;
  version: number;
  trigger: string;
  state: string;
  attempt: number;
  run_as: string | null;
  queued_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_s: number | null;
  error: string | null;
  outputs: string[];
};

export type RunStatement = {
  idx: number;
  trino_query_id: string | null;
  state: string;
  started_at: string | null;
  finished_at: string | null;
  rows: number | null;
  result: unknown;
  error: string | null;
};

export type RunDetail = Run & { statements: RunStatement[] };

export type ScheduleRow = { id: string; name?: string; cron: string; timezone?: string; enabled?: boolean };

export const ACTIVE_STATES = ['queued', 'running'];

/** The run id is `run_id` in the view rows; a detail response may carry it as `id`. */
export const runIdOf = (r: { run_id?: string; id?: string }): string => r.run_id ?? r.id ?? '';

export function useJobs() {
  return useQuery({ queryKey: ['jobs', 'list'], queryFn: () => api.get<Page<Job>>('/jobs/jobs') });
}

export function useJob(id: string) {
  return useQuery({ queryKey: ['jobs', 'job', id], queryFn: () => api.get<Job>(`/jobs/jobs/${id}`), enabled: !!id });
}

export function useJobVersion(id: string, version: number | undefined) {
  return useQuery({
    queryKey: ['jobs', 'version', id, version],
    queryFn: () => api.get<JobVersion>(`/jobs/jobs/${id}/versions/${version}`),
    enabled: !!id && version != null,
  });
}

export function useJobVersions(id: string) {
  return useQuery({
    queryKey: ['jobs', 'versions', id],
    queryFn: () => api.get<Page<JobVersion>>(`/jobs/jobs/${id}/versions`),
    enabled: !!id,
  });
}

export function useRuns(filter: { job_id?: string; state?: string } = {}) {
  return useQuery({
    queryKey: ['jobs', 'runs', filter],
    queryFn: () => api.get<Page<Run>>('/jobs/runs', { job_id: filter.job_id, state: filter.state || undefined }),
    refetchInterval: 5000,
  });
}

export function useRun(id: string) {
  return useQuery({
    queryKey: ['jobs', 'run', id],
    queryFn: () => api.get<RunDetail>(`/jobs/runs/${id}`),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data && ACTIVE_STATES.includes(q.state.data.state) ? 3000 : false),
  });
}

/** Schedules for one job; only call when useFeatureInstalled('schedules') is true. */
export function useJobSchedules(jobId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['jobs', 'schedules', jobId],
    queryFn: () => api.get<Page<ScheduleRow>>('/schedules/schedules', { target_type: 'job', target_id: jobId }),
    enabled: enabled && !!jobId,
    retry: false,
  });
}

export function useInvalidateJobs() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ['jobs'] });
}

export function useRollback(jobId: string) {
  const invalidate = useInvalidateJobs();
  return useMutation({
    mutationFn: (version: number) => api.post<Job>(`/jobs/jobs/${jobId}/rollback`, { version }),
    onSuccess: () => invalidate(),
  });
}

export function useRunNow(jobId: string) {
  return useMutation({
    mutationFn: (params: ParamMap) => api.post<Run>(`/jobs/jobs/${jobId}/run`, { params }),
  });
}

export function useCancelRun(runId: string) {
  const invalidate = useInvalidateJobs();
  return useMutation({
    mutationFn: () => api.post<Run>(`/jobs/runs/${runId}/cancel`),
    onSuccess: () => invalidate(),
  });
}

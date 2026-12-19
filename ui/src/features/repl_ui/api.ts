import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../shell/api';
import { errorMessage, pushToast } from '../../shell/components';
import type { CatalogRow, DriftEvent, DriftPolicy, Page, ReconcileRun, ReplJob, ReplRun, Schedule, TestResult } from './model';
import { isActive } from './model';

export const QK = ['repl_ui'] as const;
const J = '/repl_jobs';

export function unwrap<T>(res: unknown): T[] {
  if (Array.isArray(res)) return res as T[];
  if (res && typeof res === 'object' && Array.isArray((res as { items?: unknown }).items)) return (res as { items: T[] }).items;
  return [];
}

export const errorText = (e: unknown) => (e instanceof ApiError ? e.message : errorMessage(e));

export function useCatalogs() {
  return useQuery({ queryKey: [...QK, 'catalogs'], queryFn: async () => unwrap<CatalogRow>(await api.get('/catalogs_admin/catalogs')) });
}

export function useJobs() {
  return useQuery({
    queryKey: [...QK, 'jobs'],
    queryFn: async () => unwrap<ReplJob>(await api.get(`${J}/jobs`)),
    refetchInterval: (q) => (q.state.data?.some((j) => isActive(j.last_status)) ? 3000 : false),
  });
}

export function useRuns(jobId: number | null) {
  return useQuery({
    queryKey: [...QK, 'runs', jobId],
    enabled: jobId != null,
    queryFn: () => api.get<Page<ReplRun>>(`${J}/jobs/${jobId}/runs`, { limit: 100 }),
    refetchInterval: (q) => (q.state.data?.items.some((r) => isActive(r.status)) ? 3000 : false),
  });
}

export function useSchedules() {
  return useQuery({
    queryKey: [...QK, 'schedules'],
    queryFn: async () => unwrap<Schedule>(await api.get('/schedules/schedules', { target_type: 'repl' })),
  });
}

export function useDriftEvents(jobId: number | null) {
  return useQuery({
    queryKey: [...QK, 'drift', jobId],
    queryFn: async () => unwrap<DriftEvent>(await api.get('/repl_schema_drift/events', jobId != null ? { job_id: jobId } : undefined)),
  });
}
export function useDriftPolicy(jobId: number | null) {
  return useQuery({
    queryKey: [...QK, 'policy', jobId],
    enabled: jobId != null,
    queryFn: () => api.get<DriftPolicy>(`/repl_schema_drift/policies/${jobId}`),
  });
}
export function useReconcileRuns(jobId: number | null) {
  return useQuery({
    queryKey: [...QK, 'reconcile', jobId],
    enabled: jobId != null,
    queryFn: async () => unwrap<ReconcileRun>(await api.get('/repl_reconcile/runs', { job_id: jobId })),
  });
}

export const replApi = {
  testSource: (name: string) => api.post<TestResult>(`/catalogs_admin/catalogs/${encodeURIComponent(name)}/test`, {}),
  createJob: (body: Record<string, unknown>) => api.post<ReplJob>(`${J}/jobs`, body),
  createSchedule: (job: ReplJob, cron: string) =>
    api.post('/schedules/schedules', { name: `repl_${job.name}`, target_type: 'repl', target_id: String(job.id), target_name: job.name, cron }),
  run: (id: number) => api.post<{ run_id: string | null }>(`${J}/jobs/${id}/run`),
  pause: (id: number) => api.post(`${J}/jobs/${id}/pause`, {}),
  resume: (id: number) => api.post(`${J}/jobs/${id}/resume`),
  checkDrift: (id: number) => api.post('/repl_schema_drift/check', { job_id: id }),
  savePolicy: (id: number, p: DriftPolicy) => api.put(`/repl_schema_drift/policies/${id}`, p),
  reconcile: (id: number, mode: 'counts' | 'keys', apply_deletes: boolean) =>
    api.post('/repl_reconcile/run', { job_id: id, mode, apply_deletes }),
};

/** Mutation with cache invalidation and toasts. */
export function useWrite<A>(fn: (arg: A) => Promise<unknown>, success: string | ((arg: A) => string)) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (_r, arg) => {
      void qc.invalidateQueries({ queryKey: QK });
      pushToast(typeof success === 'string' ? success : success(arg), 'success');
    },
    onError: (e) => pushToast(errorText(e), 'error', 8000),
  });
}

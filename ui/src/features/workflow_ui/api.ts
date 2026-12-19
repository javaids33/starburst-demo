import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';

export type Page<T> = { items: T[]; total: number };
export type TriggerRule = 'all_success' | 'all_done' | 'one_success';
export const TRIGGER_RULES: TriggerRule[] = ['all_success', 'all_done', 'one_success'];

export type DagNodeSpec = {
  key: string;
  job_id: string;
  job_version: number | null;
  trigger_rule: TriggerRule;
  hold_until_fresh: boolean;
  /** display only, resolved client side */
  job_name?: string;
};
export type DagEdgeSpec = { from: string; to: string };

export type DagRow = {
  id: string;
  name: string;
  owner: string | null;
  team: string | null;
  description: string | null;
  current_version: number;
  max_parallel: number;
  generated: boolean;
  generated_by?: string | null;
  last_state?: string | null;
  updated_at?: string | null;
};
export type Dag = DagRow & {
  nodes: DagNodeSpec[];
  edges: DagEdgeSpec[];
  version?: number;
  last_run?: { id: string; state: string; finished_at: string | null } | null;
};
export type DagVersion = {
  dag_id: string;
  version: number;
  nodes: DagNodeSpec[];
  edges: DagEdgeSpec[];
  created_by: string | null;
  created_at: string;
};
export type JobRow = { id: string; name: string; team?: string | null; generated?: boolean; description?: string | null };

export type DagRunRow = {
  run_id: string;
  dag_id: string;
  dag_name: string;
  version: number;
  state: string;
  trigger: string;
  started_at: string | null;
  finished_at: string | null;
  duration_s: number | null;
  failed_nodes: number;
  held_nodes: number;
};
export type NodeRun = {
  node_key: string;
  job_id: string | null;
  job_name: string | null;
  state: string;
  job_run_id: string | null;
  hold_reason: string | null;
  error?: string | null;
  outputs?: string[] | null;
  started_at: string | null;
  finished_at: string | null;
};
export type DagRunDetail = DagRunRow & { nodes: NodeRun[]; params?: Record<string, unknown>; run_as?: string | null };
export type JobRunStatement = {
  idx: number;
  trino_query_id: string | null;
  state: string;
  rows?: number | null;
  sql?: string | null;
  error?: string | null;
};
export type JobRunDetail = { error?: string | null; statements?: JobRunStatement[] };
export type ScheduleRow = { id: string; target_id: string; cron: string; enabled: boolean; timezone?: string };
export type Suggestion = { from: string; to: string; confidence?: number };

export const TERMINAL_RUN = ['succeeded', 'failed', 'cancelled'];

export const useDags = () => useQuery({ queryKey: ['wf', 'dags'], queryFn: () => api.get<Page<DagRow>>('/dags/dags') });
export const useDagSchedules = () =>
  useQuery({
    queryKey: ['wf', 'dag-schedules'],
    queryFn: () => api.get<Page<ScheduleRow>>('/schedules/schedules', { target_type: 'dag' }),
    retry: false,
  });
export const useDag = (id: string | undefined) =>
  useQuery({ queryKey: ['wf', 'dag', id], queryFn: () => api.get<Dag>(`/dags/dags/${id}`), enabled: !!id });
export const useDagVersions = (id: string | undefined) =>
  useQuery({ queryKey: ['wf', 'versions', id], queryFn: () => api.get<Page<DagVersion>>(`/dags/dags/${id}/versions`), enabled: !!id });
export const useJobs = () => useQuery({ queryKey: ['wf', 'jobs'], queryFn: () => api.get<Page<JobRow>>('/jobs/jobs') });
export const useDagRuns = (dagId: string | undefined) =>
  useQuery({ queryKey: ['wf', 'runs', dagId], queryFn: () => api.get<Page<DagRunRow>>('/dags/runs', { dag_id: dagId, limit: 50 }), enabled: !!dagId });

/** Polls every 2s until the run reaches a terminal state. */
export const useDagRun = (runId: string | undefined) =>
  useQuery({
    queryKey: ['wf', 'run', runId],
    queryFn: () => api.get<DagRunDetail>(`/dags/runs/${runId}`),
    enabled: !!runId,
    refetchInterval: (q) => (q.state.data && TERMINAL_RUN.includes(q.state.data.state) ? false : 2000),
  });
export const useJobRun = (id: string | null | undefined) =>
  useQuery({ queryKey: ['wf', 'jobrun', id], queryFn: () => api.get<JobRunDetail>(`/jobs/runs/${id}`), enabled: !!id, retry: false });
export const useSuggestions = (dagId: string | undefined, enabled: boolean) =>
  useQuery({
    queryKey: ['wf', 'suggestions', dagId],
    queryFn: () => api.get<Page<Suggestion>>('/dag_edge_inference/suggestions', { dag_id: dagId }),
    enabled: enabled && !!dagId,
    retry: false,
  });

export function useSaveDag(id: string | undefined) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (spec: {
      name: string;
      description: string | null;
      max_parallel: number;
      nodes: DagNodeSpec[];
      edges: DagEdgeSpec[];
    }) => {
      const nodes = spec.nodes.map((n) => ({
        key: n.key,
        job_id: n.job_id,
        job_version: n.job_version,
        trigger_rule: n.trigger_rule,
        hold_until_fresh: n.hold_until_fresh,
      }));
      const body = { ...spec, nodes };
      return id ? api.put<Dag>(`/dags/dags/${id}`, body) : api.post<Dag>('/dags/dags', body);
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['wf'] }),
  });
}

export function useRunDag(id: string | undefined) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ run_id: string }>(`/dags/dags/${id}/run`, {}),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['wf'] }),
  });
}
export function useRunAction(runId: string, action: 'retry_failed' | 'cancel') {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<unknown>(`/dags/runs/${runId}/${action}`, {}),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['wf', 'run', runId] }),
  });
}
export function useAcceptSuggestion(dagId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (s: Suggestion) => api.post<unknown>('/dag_edge_inference/accept', { dag_id: dagId, from: s.from, to: s.to }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['wf'] }),
  });
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';

/** One mirrored definition version from workflow_state_iceberg (GET /history/{id}). */
export type WorkflowVersion = {
  workflow_id: string;
  workflow_type: string;
  version: number;
  name: string | null;
  definition: unknown;
  author: string | null;
  created_at: string | null;
  content_hash: string | null;
  cluster_id: string | null;
  as_of?: string | null;
};
export type HistoryResponse = {
  workflow_id: string;
  as_of: string | null;
  items: WorkflowVersion[];
  total: number;
};
export type IcebergStatus = { cluster_id: string; schema: string; items: unknown[]; total: number };
export type RestoreResult = {
  workflow_id: string;
  workflow_type: string;
  restored_version: number;
  new_version: number;
  action: string;
  content_hash: string;
};

export const WORKFLOW_TYPES = ['dag', 'job', 'mv'] as const;
export type WorkflowType = (typeof WORKFLOW_TYPES)[number];

export const FEATURE_ID = 'workflow_state_iceberg';

/** Cluster the mirror was written from (the status endpoint reports it even with no rows). */
export const useIcebergStatus = (enabled: boolean) =>
  useQuery({
    queryKey: ['wfh', 'status'],
    queryFn: () => api.get<IcebergStatus>(`/${FEATURE_ID}`),
    enabled,
    retry: false,
  });

/** Version timeline for one workflow; `asOf` is an ISO timestamp (time travel). */
export const useWorkflowHistory = (
  workflowId: string | undefined,
  workflowType: string | undefined,
  asOf: string | undefined,
) =>
  useQuery({
    queryKey: ['wfh', 'history', workflowId, workflowType ?? '', asOf ?? ''],
    queryFn: () =>
      api.get<HistoryResponse>(`/${FEATURE_ID}/history/${encodeURIComponent(workflowId ?? '')}`, {
        as_of: asOf,
        workflow_type: workflowType,
      }),
    enabled: !!workflowId,
    retry: false,
  });

/** Restores a version as a new local version (admin only; the server answers 403 otherwise). */
export function useRestoreVersion() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { workflowId: string; version: number; workflowType?: string }) =>
      api.post<RestoreResult>(`/${FEATURE_ID}/restore`, {
        workflow_id: args.workflowId,
        version: args.version,
        workflow_type: args.workflowType ?? null,
      }),
    onSuccess: (_r, vars) => {
      void qc.invalidateQueries({ queryKey: ['wfh', 'history', vars.workflowId] });
      void qc.invalidateQueries({ queryKey: ['wf'] });
    },
  });
}

import { api } from '../../shell/api';

/** Shapes follow docs/features/import_dbt.md (API /api/v1/import_dbt). */
export type ImportOptions = {
  overrides?: Record<string, string>;
  default_catalog?: string;
  dag_name?: string;
  team?: string;
  include_tests?: boolean;
};

export type PlanNode = {
  key: string;
  unique_id: string;
  name: string;
  resource_type: 'model' | 'seed' | 'test';
  materialization: string | null;
  action: 'mv' | 'job' | 'check' | 'inline' | 'seed';
  fqn: string | null;
  job_name: string | null;
  severity: 'error' | 'warn' | null;
  depends_on: string[];
  flags: string[];
  best_effort?: boolean;
};

export type PreviewResult = {
  project: string;
  schema_version: string | null;
  dag_name: string;
  nodes: PlanNode[];
  edges: { from: string; to: string }[];
  dag: { nodes: { key: string; job_name: string; action: string }[]; edges: { from: string; to: string }[] };
  summary: { nodes: number; managed_mvs: number; jobs: number; dag_nodes: number; dag_edges: number; warnings: number };
  warnings: string[];
  conflicts: string[];
};

export type ApplyResult = {
  batch_id: string;
  project: string;
  dag_id: string;
  dag_name: string;
  created: { mvs: { id: number; fqn: string }[]; jobs: { id: string; name: string }[]; dag: { id: string; name: string }[] };
  summary: PreviewResult['summary'];
  warnings: string[];
};

export const previewImport = (manifest: unknown, options: ImportOptions) =>
  api.post<PreviewResult>('/import_dbt/preview', { manifest, ...options });
export const applyImport = (manifest: unknown, options: ImportOptions) =>
  api.post<ApplyResult>('/import_dbt/apply', { manifest, ...options });

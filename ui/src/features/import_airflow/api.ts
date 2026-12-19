import { ApiError, BASE, api, getUser } from '../../shell/api';

/** Shapes follow docs/features/import_airflow.md (API /api/v1/import_airflow). */
export type Statement = { kind: 'sql'; sql: string };
export type ImportJob = {
  task_id: string;
  name: string;
  operator: string;
  statements: Statement[];
  params: Record<string, unknown>;
  stub: boolean;
  retries?: number;
  warnings: string[];
};
export type ImportDag = {
  dag_id: string;
  name: string;
  file: string;
  cron: string | null;
  schedule_source: string | null;
  jobs: ImportJob[];
  edges: { from: string; to: string }[];
  warnings: string[];
};
export type Preview = {
  dags: ImportDag[];
  warnings: string[];
  files: string[];
  summary: { dags: number; jobs: number; edges: number; stubs: number; warnings: number };
};
export type ApplyResult = {
  batch_id: string;
  dags: { name: string; dag_id: string; job_ids: Record<string, string>; schedule_id: string | null; cron: string | null }[];
  jobs: number;
  schedules: number;
  warnings: string[];
};

/** Multipart upload; the shared api client only speaks JSON. */
export async function previewFiles(files: File[]): Promise<Preview> {
  const fd = new FormData();
  files.forEach((f) => fd.append('files', f, f.name));
  const headers: Record<string, string> = { Accept: 'application/json' };
  const user = getUser();
  if (user) headers['X-Starkey-User'] = user;
  const res = await fetch(`${BASE}/import_airflow/preview`, { method: 'POST', headers, body: fd });
  const text = await res.text();
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = text;
  }
  if (!res.ok) {
    const detail = parsed && typeof parsed === 'object' && 'detail' in parsed ? (parsed as { detail: unknown }).detail : null;
    throw new ApiError(res.status, typeof detail === 'string' ? detail : `${res.status} error`, parsed);
  }
  return parsed as Preview;
}

export const applyImport = (body: { dags: ImportDag[]; team?: string | null; name_prefix?: string }) =>
  api.post<ApplyResult>('/import_airflow/apply', body);

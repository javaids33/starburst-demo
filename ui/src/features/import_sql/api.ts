import { ApiError, BASE, api, getUser } from '../../shell/api';

/** Shapes follow docs/features/import_sql.md (API /api/v1/import_sql). */
export type SqlFile = { path: string; sql: string };

export type ProposalJob = {
  name: string;
  path: string;
  statements: { kind: 'sql'; sql: string }[];
  reads: string[];
  writes: string[];
};
export type ProposalEdge = { from: string; to: string; source: 'inferred' | 'header'; via: string[] };

export type Preview = {
  batch_id: string;
  source_name: string | null;
  jobs: ProposalJob[];
  edges: ProposalEdge[];
  warnings: string[];
};

export type ApplyResult = {
  batch_id: string;
  jobs: { name: string; job_id: string; path: string }[];
  dag: { id: string; name: string } | null;
  edges: { from: string; to: string; source: string }[];
};

export type Defaults = { default_catalog?: string; default_schema?: string; source_name?: string };

const BASE_PATH = '/import_sql';

export const previewFiles = (files: SqlFile[], defaults: Defaults) =>
  api.post<Preview>(`${BASE_PATH}/preview`, { files, ...defaults });

/** Zip uploads are multipart, which the shared api client does not do; same headers and error shape. */
export async function previewZip(file: File, defaults: Defaults): Promise<Preview> {
  const form = new FormData();
  form.append('file', file);
  for (const [k, v] of Object.entries(defaults)) if (v) form.append(k, v);
  const headers: Record<string, string> = { Accept: 'application/json' };
  const user = getUser();
  if (user) headers['X-Starkey-User'] = user;
  const res = await fetch(`${BASE}${BASE_PATH}/preview`, { method: 'POST', headers, body: form });
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = body && typeof body === 'object' && 'detail' in body ? (body as { detail: unknown }).detail : null;
    throw new ApiError(res.status, typeof detail === 'string' ? detail : `${res.status} error`, body);
  }
  return body as Preview;
}

export const applyBatch = (batch_id: string, renames: Record<string, string>) =>
  api.post<ApplyResult>(`${BASE_PATH}/apply`, { batch_id, renames });

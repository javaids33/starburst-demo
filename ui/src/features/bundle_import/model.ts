import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, api, BASE, getUser } from '../../shell/api';

export const KEY = ['bundle_import'] as const;

/** Known actions get colours; anything else renders muted. */
export type PlanAction = 'create' | 'update' | 'alter' | 'replace' | 'noop' | 'blocked' | 'conflict' | (string & {});

export interface PlanItem {
  id: string;
  provider: string;
  /** Canonical fqn of the object (or a label such as 'schema iceberg.demo'). */
  fqn: string | null;
  /** Object kind (table, view, job, dag, ...). */
  kind?: string | null;
  action: PlanAction;
  /** Statement that apply would run (dry run: shown only, never executed). */
  sql: string | null;
  /** Secret refs this item needs. */
  secret_refs?: string[];
  /** Refs that are still missing; non-empty only for blocked items. */
  missing_secrets?: string[];
  reason?: string | null;
}

export interface ImportPlan {
  id: string;
  bundle_sha: string;
  source_env: string | null;
  created_at: string;
  status: string;
  items: PlanItem[];
}

export interface ApplyResult {
  plan_id?: string;
  item_id: string;
  status: string;
  sql: string | null;
  error: string | null;
  ts: string;
}

export type OnConflict = 'skip' | 'fail';

export interface PushResult {
  status?: string;
  plan_id?: string | null;
  error?: string | null;
}

export interface EnvRow {
  name: string;
  kind?: string;
}

export interface ExportRow {
  id: string;
  created_at: string;
  sha256: string;
  source_env?: string | null;
}

export type Tone = 'success' | 'info' | 'warn' | 'danger' | 'muted';

const ACTION_TONE: Record<string, Tone> = {
  create: 'success',
  update: 'info',
  alter: 'info',
  replace: 'info',
  noop: 'muted',
  blocked: 'warn',
  conflict: 'danger',
};

export function actionTone(action: string): Tone {
  return ACTION_TONE[action] ?? 'muted';
}

/** Blocked items wait for secrets and can never be applied. */
export function isSelectable(item: PlanItem): boolean {
  return item.action !== 'blocked';
}

/** Default checkbox state: everything applicable except no-ops. */
export function defaultSelection(items: PlanItem[]): string[] {
  return items.filter((i) => isSelectable(i) && i.action !== 'noop').map((i) => i.id);
}

/** Unique, sorted secret refs still missing across blocked items. */
export function missingSecretRefs(items: PlanItem[]): string[] {
  const refs = new Set<string>();
  for (const i of items) if (i.action === 'blocked') for (const r of i.missing_secrets ?? []) refs.add(r);
  return [...refs].sort();
}

export function countByAction(items: PlanItem[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const i of items) out[i.action] = (out[i.action] ?? 0) + 1;
  return out;
}

function detailOf(parsed: unknown, status: number, statusText: string): string {
  if (parsed && typeof parsed === 'object') {
    const d = (parsed as { detail?: unknown }).detail;
    if (typeof d === 'string' && d) return d;
  }
  return `${status} ${statusText || 'error'}`;
}

function parseBody(text: string): unknown {
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

/** Multipart upload of a .tcbundle; the api.ts JSON helpers cannot send FormData. */
export async function uploadPlan(file: File): Promise<ImportPlan> {
  const fd = new FormData();
  fd.append('file', file, file.name);
  const headers: Record<string, string> = { Accept: 'application/json' };
  const user = getUser();
  if (user) headers['X-Console-User'] = user;
  const res = await fetch(`${BASE}/bundle_import/plans`, { method: 'POST', headers, body: fd });
  const parsed = parseBody(await res.text());
  if (!res.ok) throw new ApiError(res.status, detailOf(parsed, res.status, res.statusText), parsed);
  return parsed as ImportPlan;
}

/** Raw item as the API sends it (item_id / name / kind / summary / payload.sql), tolerant of the older id/fqn/sql shape. */
type RawItem = Partial<PlanItem> & {
  item_id?: string;
  name?: string | null;
  kind?: string | null;
  summary?: string | null;
  payload?: { sql?: string[] | string | null } | null;
};

export function normalizeItem(raw: RawItem): PlanItem {
  const id = raw.id ?? raw.item_id ?? '';
  const stmts = raw.payload?.sql;
  const payloadSql = Array.isArray(stmts) ? stmts.join(';\n') : typeof stmts === 'string' ? stmts : null;
  const name = raw.fqn ?? raw.name ?? null;
  return {
    ...raw,
    id,
    provider: raw.provider ?? '',
    fqn: name,
    kind: raw.kind ?? null,
    action: raw.action ?? 'noop',
    sql: raw.sql ?? payloadSql ?? null,
    reason: raw.reason ?? raw.summary ?? null,
  };
}

export function normalizePlan(raw: Omit<ImportPlan, 'items'> & { items?: RawItem[] }): ImportPlan {
  return { ...raw, items: (raw.items ?? []).map(normalizeItem) };
}

export function usePlan(planId: string) {
  return useQuery({
    queryKey: [...KEY, 'plan', planId],
    queryFn: async () => normalizePlan(await api.get<Parameters<typeof normalizePlan>[0]>(`/bundle_import/plans/${encodeURIComponent(planId)}`)),
    staleTime: 0,
  });
}

export function usePlanResults(planId: string) {
  return useQuery({
    queryKey: [...KEY, 'results', planId],
    queryFn: () => api.get<{ items: ApplyResult[]; total: number }>(`/bundle_import/plans/${encodeURIComponent(planId)}/results`),
    staleTime: 0,
  });
}

export function useUploadPlan() {
  return useMutation({ mutationFn: (file: File) => uploadPlan(file) });
}

export function useStoreSecrets(planId: string) {
  const qc = useQueryClient();
  return useMutation({
    /** Body is {ref: value}; values are never echoed back and never logged. */
    mutationFn: (values: Record<string, string>) => api.post<ImportPlan>(`/bundle_import/plans/${encodeURIComponent(planId)}/secrets`, values),
    onSettled: () => qc.invalidateQueries({ queryKey: [...KEY, 'plan', planId] }),
  });
}

export function useApply(planId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { item_ids: string[]; on_conflict: OnConflict }) =>
      api.post<unknown>(`/bundle_import/plans/${encodeURIComponent(planId)}/apply`, body),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: [...KEY, 'plan', planId] });
      void qc.invalidateQueries({ queryKey: [...KEY, 'results', planId] });
    },
  });
}

export function usePush() {
  return useMutation({
    mutationFn: (body: { export_id: string; env: string }) => api.post<PushResult>('/bundle_import/push', body),
  });
}

export function useEnvNames() {
  return useQuery({
    queryKey: [...KEY, 'envs'],
    queryFn: () => api.get<{ items: EnvRow[]; total: number }>('/environments/envs'),
    staleTime: 30_000,
  });
}

export function useExportList() {
  return useQuery({
    queryKey: [...KEY, 'exports'],
    queryFn: () => api.get<{ items: ExportRow[]; total: number }>('/bundle_export/exports'),
    staleTime: 30_000,
  });
}

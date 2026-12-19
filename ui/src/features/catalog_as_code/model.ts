import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, BASE, getUser } from '../../shell/api';

export interface Scope {
  catalogs: string[];
  schemas: string[];
}
export interface CommitStats {
  added: number;
  removed: number;
  changed: number;
  files: number;
}
export interface Commit {
  sha: string;
  short: string;
  author: string;
  time: number;
  message: string;
  parents: string[];
  stats?: CommitStats;
}
export interface ExportResult {
  sha: string;
  short: string;
  committed: boolean;
  stats: CommitStats;
  covered: string[];
  warnings?: string[];
}
export type Change = 'added' | 'removed' | 'changed';
export interface DiffItem {
  path: string;
  name: string;
  kind: string;
  change: Change;
  fields: string[];
  additions: number;
  deletions: number;
  diff?: string;
  old?: string;
  new?: string;
  truncated?: boolean;
}
export interface Summary {
  added: number;
  removed: number;
  changed: number;
  total: number;
}
export interface DiffResult {
  from: string;
  to: string;
  summary: Summary;
  items: DiffItem[];
  covered: string[];
}
export interface Drift {
  has_baseline: boolean;
  drifted: boolean;
  head: string | null;
  head_message?: string;
  head_time?: number;
  covered?: string[];
  summary: Summary;
  items: DiffItem[];
  warnings?: string[];
}

export const LIVE = 'live';
const KEY = ['catalog_as_code'] as const;
const P = '/catalog_as_code';

export function useHistory() {
  return useQuery({ queryKey: [...KEY, 'history'], queryFn: () => api.get<{ items: Commit[]; total: number; repo: string }>(`${P}/history`) });
}
export function useDrift() {
  return useQuery({ queryKey: [...KEY, 'drift'], queryFn: () => api.get<Drift>(`${P}/drift`), staleTime: 15_000 });
}
export function useDiff(from: string | null, to: string | null) {
  return useQuery({
    queryKey: [...KEY, 'diff', from, to],
    queryFn: () => api.get<DiffResult>(`${P}/diff`, { from, to }),
    enabled: !!from && !!to,
  });
}
export function useCatalogs() {
  return useQuery({
    queryKey: [...KEY, 'catalogs'],
    queryFn: () => api.get<{ items: { name: string }[] }>('/bundle_export/catalogs'),
    staleTime: 30_000,
  });
}
export function useSchemas(catalog: string) {
  return useQuery({
    queryKey: [...KEY, 'schemas', catalog],
    queryFn: () => api.get<{ items: { name: string }[] }>(`/bundle_export/catalogs/${encodeURIComponent(catalog)}/schemas`),
    staleTime: 30_000,
  });
}
export function useExport() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { scope: Scope; message: string }) => api.post<ExportResult>(`${P}/export`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

export function buildScope(catalog: string, whole: boolean, schemas: Set<string>): Scope {
  if (whole) return { catalogs: [catalog], schemas: [] };
  return { catalogs: [], schemas: [...schemas].sort().map((s) => `${catalog}.${s}`) };
}

export async function downloadZip(ref: string): Promise<void> {
  const headers: Record<string, string> = {};
  const user = getUser();
  if (user) headers['X-Console-User'] = user;
  const res = await fetch(`${BASE}${P}/download/${encodeURIComponent(ref)}`, { headers });
  if (!res.ok) throw new Error(`download failed: ${res.status}`);
  const blob = await res.blob();
  const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')?.[1] ?? `catalog-${ref.slice(0, 8)}.zip`;
  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}

// ---------------------------------------------------------------- diff rendering
export interface DiffRow {
  kind: 'hunk' | 'ctx' | 'add' | 'del' | 'chg';
  left: string;
  right: string;
}

/** Parse a unified diff into side-by-side rows (a run of '-' lines is paired with the '+' lines that follow it). */
export function toRows(diff: string): DiffRow[] {
  const rows: DiffRow[] = [];
  let dels: string[] = [];
  let adds: string[] = [];
  const flush = () => {
    const n = Math.max(dels.length, adds.length);
    for (let i = 0; i < n; i++) {
      const l = dels[i];
      const r = adds[i];
      rows.push({ kind: l !== undefined && r !== undefined ? 'chg' : l !== undefined ? 'del' : 'add', left: l ?? '', right: r ?? '' });
    }
    dels = [];
    adds = [];
  };
  for (const line of diff.split('\n')) {
    if (line.startsWith('---') || line.startsWith('+++')) continue;
    if (line.startsWith('@@')) {
      flush();
      rows.push({ kind: 'hunk', left: line, right: line });
    } else if (line.startsWith('-')) dels.push(line.slice(1));
    else if (line.startsWith('+')) adds.push(line.slice(1));
    else if (line.startsWith(' ')) {
      flush();
      rows.push({ kind: 'ctx', left: line.slice(1), right: line.slice(1) });
    }
  }
  flush();
  return rows;
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, BASE, getUser } from '../../shell/api';

export interface BundleFileEntry {
  path: string;
  sha256: string;
  size: number;
}
export interface ExportResult {
  id: string;
  files: BundleFileEntry[];
  required_secrets: string[];
  sha256: string;
  size: number;
  signed: boolean;
  created_at: string;
  source_env: string;
}
export interface ExportHistoryItem {
  id: string;
  created_at: string;
  selection: { catalogs?: string[]; schemas?: string[]; providers?: string[] };
  sha256: string;
  size: number;
  signed: boolean;
  actor: string;
}
export interface Provider {
  id: string;
  order: number;
}
export interface ExportRequest {
  catalogs: string[];
  schemas: string[];
  providers: string[];
}

const KEY = ['bundle_export'] as const;

export function useProviders() {
  return useQuery({
    queryKey: [...KEY, 'providers'],
    queryFn: () => api.get<{ items: Provider[]; total: number; signing: boolean }>('/bundle_export/providers'),
    staleTime: 30_000,
  });
}
export function useCatalogs() {
  return useQuery({
    queryKey: [...KEY, 'catalogs'],
    queryFn: () => api.get<{ items: { name: string }[]; total: number }>('/bundle_export/catalogs'),
    staleTime: 30_000,
  });
}
export function useSchemas(catalog: string, enabled: boolean) {
  return useQuery({
    queryKey: [...KEY, 'schemas', catalog],
    queryFn: () => api.get<{ items: { name: string }[]; total: number }>(`/bundle_export/catalogs/${encodeURIComponent(catalog)}/schemas`),
    enabled,
    staleTime: 30_000,
  });
}
export function useHistory() {
  return useQuery({
    queryKey: [...KEY, 'history'],
    queryFn: () => api.get<{ items: ExportHistoryItem[]; total: number }>('/bundle_export/exports'),
  });
}
export function useCreateExport() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ExportRequest) => api.post<ExportResult>('/bundle_export/exports', body),
    onSuccess: () => qc.invalidateQueries({ queryKey: [...KEY, 'history'] }),
  });
}
export function useFilePreview(id: string | null, path: string | null) {
  return useQuery({
    queryKey: [...KEY, 'file', id, path],
    queryFn: () =>
      api.get<{ path: string; size: number; truncated: boolean; content: string }>(
        `/bundle_export/exports/${encodeURIComponent(id ?? '')}/file`,
        { path },
      ),
    enabled: !!id && !!path,
  });
}

/** Fetch the zip with the shell's identity header and hand it to the browser as a file. */
export async function downloadBundle(id: string): Promise<void> {
  const headers: Record<string, string> = {};
  const user = getUser();
  if (user) headers['X-Console-User'] = user;
  const res = await fetch(`${BASE}/bundle_export/exports/${encodeURIComponent(id)}/download`, { headers });
  if (!res.ok) throw new Error(`download failed: ${res.status}`);
  const blob = await res.blob();
  const cd = res.headers.get('Content-Disposition') ?? '';
  const name = /filename="([^"]+)"/.exec(cd)?.[1] ?? `${id}.tcbundle`;
  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}

export function buildRequest(
  catalogs: Set<string>,
  schemas: Set<string>,
  providers: Set<string>,
  allProviders: string[],
): ExportRequest {
  const picked = [...providers].sort();
  return {
    catalogs: [...catalogs].sort(),
    // schemas of an already selected catalog are implied
    schemas: [...schemas].filter((s) => !catalogs.has(s.split('.')[0])).sort(),
    providers: picked.length === allProviders.length ? [] : picked,
  };
}

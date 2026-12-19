import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../../shell/api';
import { errorMessage, pushToast } from '../../shell/components';
import type { CatalogHealth, CatalogRow, CatalogVersion, ConnectorTemplate, HistoryEntry, TestResult } from './model';

const B = '/catalogs_admin';
const enc = (name: string) => encodeURIComponent(name);
export const QK = ['catalogs_admin'] as const;

/** Accepts either a bare array or {items: [...]} from list endpoints. */
export function unwrapList<T>(res: unknown): T[] {
  if (Array.isArray(res)) return res as T[];
  if (res && typeof res === 'object' && Array.isArray((res as { items?: unknown }).items)) return (res as { items: T[] }).items;
  return [];
}

export function useConnectors() {
  return useQuery({
    queryKey: [...QK, 'connectors'],
    queryFn: async () => unwrapList<ConnectorTemplate>(await api.get(`${B}/connectors`)),
    staleTime: 300_000,
  });
}

export function useCatalogs() {
  return useQuery({
    queryKey: [...QK, 'catalogs'],
    queryFn: async () => unwrapList<CatalogRow>(await api.get(`${B}/catalogs`)),
  });
}

/** Federation health per catalog name; failures degrade to an empty map (the columns just show dashes). */
export function useCatalogHealth() {
  return useQuery({
    queryKey: [...QK, 'health'],
    queryFn: async () => {
      try {
        const res = await api.get<{ items?: Record<string, CatalogHealth> }>(`${B}/health`);
        return res?.items ?? {};
      } catch {
        return {} as Record<string, CatalogHealth>;
      }
    },
    refetchInterval: 60_000,
  });
}

export function useVersions(name: string) {
  return useQuery({
    queryKey: [...QK, 'versions', name],
    queryFn: async () => unwrapList<CatalogVersion>(await api.get(`${B}/catalogs/${enc(name)}/versions`)),
    enabled: !!name,
  });
}

export function useHistory(name: string) {
  return useQuery({
    queryKey: [...QK, 'history', name],
    queryFn: async () => unwrapList<HistoryEntry>(await api.get(`${B}/catalogs/${enc(name)}/history`)),
    enabled: !!name,
  });
}

/** Writes. Each one is a plain call; useWrite wraps it with invalidation and toasts. */
export const catalogApi = {
  create: (body: { name: string; connector: string; properties: Record<string, string>; note?: string }) =>
    api.post<unknown>(`${B}/catalogs`, body),
  update: (name: string, body: { properties: Record<string, string>; note?: string }) =>
    api.put<unknown>(`${B}/catalogs/${enc(name)}`, body),
  /** Tests the stored definition; with a body it tests the proposed (unsaved) one. */
  test: (name: string, body?: { connector: string; properties: Record<string, string> }) =>
    api.post<TestResult>(`${B}/catalogs/${enc(name)}/test`, body ?? {}),
  setEnabled: (name: string, enabled: boolean) => api.post<unknown>(`${B}/catalogs/${enc(name)}/${enabled ? 'enable' : 'disable'}`),
  rollback: (name: string, version: number) => api.post<unknown>(`${B}/catalogs/${enc(name)}/rollback/${version}`),
  remove: (name: string) => api.del<unknown>(`${B}/catalogs/${enc(name)}`, { confirm: name }),
  adopt: (name: string, body: { connector: string; properties: Record<string, string> }) =>
    api.post<unknown>(`${B}/adopt/${enc(name)}`, body),
};

export function errorText(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return errorMessage(e);
}

/** Mutation with cache invalidation for the catalog admin queries and a toast on success or failure. */
export function useWrite<A>(fn: (arg: A) => Promise<unknown>, success: string | ((arg: A) => string)) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (_res, arg) => {
      void qc.invalidateQueries({ queryKey: QK });
      pushToast(typeof success === 'string' ? success : success(arg), 'success');
    },
    onError: (e) => pushToast(errorText(e), 'error', 8000),
  });
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';

export type EnvKind = 'dev' | 'uat' | 'prod';
export const KINDS: EnvKind[] = ['dev', 'uat', 'prod'];

export interface Environment {
  name: string;
  kind: EnvKind;
  trino_url: string;
  api_url: string | null;
  token_env: string | null;
  air_gapped: boolean;
  is_local: boolean;
  color: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface EnvWrite {
  name?: string;
  kind: EnvKind;
  trino_url: string;
  api_url: string | null;
  token_env: string | null;
  air_gapped: boolean;
  color: string | null;
}

export interface PingResult {
  ok: boolean;
  version: string | null;
  features: string[];
  error?: string;
}

export const ENVS_KEY = ['environments', 'envs'] as const;

export function useEnvironments(enabled = true) {
  return useQuery({
    queryKey: ENVS_KEY,
    queryFn: () => api.get<{ items: Environment[]; total: number }>('/environments/envs'),
    enabled,
    staleTime: 30_000,
  });
}

export function usePing(name: string) {
  return useMutation({
    mutationFn: () => api.post<PingResult>(`/environments/envs/${encodeURIComponent(name)}/ping`),
  });
}

export function useEnvWrite() {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ENVS_KEY });
  return {
    create: useMutation({
      mutationFn: (body: EnvWrite & { name: string }) => api.post<Environment>('/environments/envs', body),
      onSuccess: refresh,
    }),
    update: useMutation({
      mutationFn: ({ name, body }: { name: string; body: Partial<EnvWrite> }) =>
        api.patch<Environment>(`/environments/envs/${encodeURIComponent(name)}`, body),
      onSuccess: refresh,
    }),
    remove: useMutation({
      mutationFn: (name: string) => api.del<{ deleted: string }>(`/environments/envs/${encodeURIComponent(name)}`),
      onSuccess: refresh,
    }),
  };
}

export const NAME_RE = /^[a-z][a-z0-9_-]{0,39}$/;
export const TOKEN_ENV_RE = /^[A-Z_][A-Z0-9_]{0,99}$/;
export const COLOR_RE = /^#[0-9a-fA-F]{6}$/;

export function validateEnv(v: { name?: string; trino_url: string; api_url: string | null; token_env: string | null; color: string | null }): string[] {
  const errs: string[] = [];
  if (v.name !== undefined && !NAME_RE.test(v.name)) errs.push('Name: lowercase letters, digits, - or _ (start with a letter, max 40).');
  if (!/^https?:\/\/[^/\s]+/.test(v.trino_url.trim())) errs.push('Trino URL must start with http:// or https://.');
  if (v.api_url && !/^https?:\/\/[^/\s]+/.test(v.api_url.trim())) errs.push('API URL must start with http:// or https://.');
  if (v.token_env && !TOKEN_ENV_RE.test(v.token_env)) errs.push('Token env var must be an environment variable name (e.g. STARKEY_UAT_TOKEN), not a value.');
  if (v.color && !COLOR_RE.test(v.color)) errs.push('Color must be a hex value like #3b82f6.');
  return errs;
}

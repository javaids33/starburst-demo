import { useQuery } from '@tanstack/react-query';
import type { AuthMode, FeatureStatus } from './types';

export const BASE = '/api/v1';

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

export const isNotInstalled = (e: unknown): boolean => e instanceof ApiError && e.status === 404;

function lsGet(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export const USER_KEY = 'console.user';
export const getUser = () => lsGet(USER_KEY);

let authMode: AuthMode = 'header';
let onUnauthorized: (() => void) | null = null;
export const setAuthMode = (m: AuthMode) => {
  authMode = m;
};
export const getAuthMode = () => authMode;
/** The app registers a navigate('/login') callback; used for 401 in session mode. */
export const setUnauthorizedHandler = (fn: (() => void) | null) => {
  onUnauthorized = fn;
};

type Params = Record<string, string | number | boolean | null | undefined>;

function url(path: string, params?: Params): string {
  const p = path.startsWith('/api/') ? path : BASE + (path.startsWith('/') ? path : '/' + path);
  if (!params) return p;
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v != null) qs.set(k, String(v));
  const s = qs.toString();
  return s ? `${p}?${s}` : p;
}

async function request<T>(method: string, path: string, opts: { params?: Params; body?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const user = getUser();
  if (user) headers['X-Console-User'] = user;
  let body: string | undefined;
  if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(opts.body);
  }
  const res = await fetch(url(path, opts.params), { method, headers, body });
  const text = await res.text();
  let parsed: unknown = text;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  } else parsed = null;
  if (!res.ok) {
    if (res.status === 401 && authMode === 'session') onUnauthorized?.();
    const detail =
      parsed && typeof parsed === 'object' && 'detail' in parsed
        ? (parsed as { detail: unknown }).detail
        : parsed && typeof parsed === 'object' && 'message' in parsed
          ? (parsed as { message: unknown }).message
          : parsed;
    const msg = typeof detail === 'string' && detail ? detail : `${res.status} ${res.statusText || 'error'}`;
    throw new ApiError(res.status, msg, parsed);
  }
  return parsed as T;
}

export const api = {
  get: <T>(path: string, params?: Params) => request<T>('GET', path, { params }),
  post: <T>(path: string, body?: unknown, params?: Params) => request<T>('POST', path, { body, params }),
  put: <T>(path: string, body?: unknown, params?: Params) => request<T>('PUT', path, { body, params }),
  patch: <T>(path: string, body?: unknown, params?: Params) => request<T>('PATCH', path, { body, params }),
  del: <T>(path: string, params?: Params) => request<T>('DELETE', path, { params }),
};

export function useFeatures() {
  return useQuery({
    queryKey: ['shell', 'features'],
    queryFn: () => api.get<FeatureStatus[]>('/features'),
    staleTime: 60_000,
    retry: false,
  });
}

/** THE way to feature-detect: true only when the feature loaded with status ok. */
export function useFeatureInstalled(id: string): boolean {
  const { data } = useFeatures();
  return !!data?.some((f) => f.id === id && f.status === 'ok');
}

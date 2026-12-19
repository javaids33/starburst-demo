import { useQuery } from '@tanstack/react-query';
import { api } from './api';
import { collectSessionProperties } from './extensions';

export interface Column {
  name: string;
  type: string;
}
export interface SqlError {
  message: string;
  error_name?: string;
  error_type?: string;
  line?: number | null;
  column?: number | null;
}
export interface SqlResult {
  queryId: string;
  columns: Column[];
  rows: unknown[][];
  error: SqlError | null;
  state: string;
}
export interface SqlOptions {
  catalog?: string;
  schema?: string;
  maxRows?: number;
  source?: string;
  clientTags?: string[];
  env?: string;
  session?: Record<string, string>;
}

interface QueryResponse {
  query_id: string;
  state: string;
  columns?: Column[];
  rows?: unknown[][];
  next_token?: string | null;
  error?: SqlError | null;
}

export const ENV_KEY = 'starkey.env';
export function getEnv(): string | undefined {
  try {
    return localStorage.getItem(ENV_KEY) ?? undefined;
  } catch {
    return undefined;
  }
}

export async function runSql(sql: string, opts: SqlOptions = {}): Promise<SqlResult> {
  const maxRows = opts.maxRows ?? 1000;
  const session = { ...collectSessionProperties(), ...(opts.session ?? {}) };
  const body: Record<string, unknown> = { sql, max_rows: maxRows };
  if (opts.catalog) body.catalog = opts.catalog;
  if (opts.schema) body.schema = opts.schema;
  if (opts.source) body.source = opts.source;
  if (opts.clientTags?.length) body.client_tags = opts.clientTags;
  const env = opts.env ?? getEnv();
  if (env) body.env = env;
  if (Object.keys(session).length) body.session = session;

  let r = await api.post<QueryResponse>('/query', body);
  const columns = r.columns ?? [];
  let rows: unknown[][] = [...(r.rows ?? [])];
  while (r.next_token && !r.error && rows.length < maxRows) {
    r = await api.get<QueryResponse>(`/query/${encodeURIComponent(r.query_id)}/results`, {
      token: r.next_token,
      max_rows: maxRows - rows.length,
    });
    if (r.columns?.length && columns.length === 0) columns.push(...r.columns);
    rows = rows.concat(r.rows ?? []);
  }
  if (rows.length > maxRows) rows = rows.slice(0, maxRows);
  return { queryId: r.query_id, columns, rows, error: r.error ?? null, state: r.state };
}

export async function cancelQuery(id: string): Promise<void> {
  await api.del(`/query/${encodeURIComponent(id)}`);
}

export function useSql(sql: string, opts: SqlOptions & { enabled?: boolean; refetchInterval?: number } = {}) {
  const { enabled = true, refetchInterval, ...sqlOpts } = opts;
  return useQuery({
    queryKey: ['shell', 'sql', sql, sqlOpts, getEnv()],
    queryFn: () => runSql(sql, sqlOpts),
    enabled,
    refetchInterval,
    retry: false,
  });
}

/** Navigate to the query editor with SQL prefilled. */
export function openInEditor(
  navigate: (to: string) => void,
  sql: string,
  opts: { catalog?: string; schema?: string } = {},
) {
  const q = new URLSearchParams({ sql });
  if (opts.catalog) q.set('catalog', opts.catalog);
  if (opts.schema) q.set('schema', opts.schema);
  navigate(`/query?${q.toString()}`);
}

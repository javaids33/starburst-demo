/** Pure helpers and API shapes for the query history page (no React, unit-tested). */

export interface Page<T> {
  items: T[];
  total: number;
}

export interface SlowQuery {
  query_id: string;
  user_name: string | null;
  source: string | null;
  state: string | null;
  wall_s: number | null;
  end_time: string | null;
  sql: string | null;
}

export interface ErrorItem {
  error_code: string;
  error_type: string;
  count: number;
  sample_query_id: string | null;
  sample_message: string | null;
}

export interface Summary {
  since: string;
  counts_by_state: Record<string, number>;
  by_source: { source: string; count: number }[];
  by_user: { user: string; count: number }[];
  top_slowest: SlowQuery[];
  top_errors: ErrorItem[];
}

export type QueryFilters = Record<string, string>;

/** Build the /query_events query string: empty filters are dropped, `text` maps to the API's `q`. */
export function queryParams(filters: QueryFilters, page: number, pageSize: number): Record<string, string | number> {
  const out: Record<string, string | number> = {
    since: filters.since || '24h',
    internal: 'false',
    exclude_platform: includePlatform(filters) ? 'false' : 'true',
    limit: pageSize,
    offset: Math.max(0, (page - 1) * pageSize),
  };
  const map: Record<string, string> = {
    user: 'user',
    source: 'source',
    state: 'state',
    query_type: 'query_type',
    tag: 'tag',
    table: 'table',
    text: 'q',
  };
  for (const [key, param] of Object.entries(map)) {
    const v = (filters[key] ?? '').trim();
    if (v) out[param] = v;
  }
  return out;
}

export function fmtPct(part: number, total: number): string {
  if (!total) return '0%';
  return `${((part / total) * 100).toFixed(1)}%`;
}

export function pathFor(queryId: string): string {
  return `/insights/queries/${encodeURIComponent(queryId)}`;
}

/** The 'Include platform traffic' toggle is stored in the URL filters as '1'. */
export function includePlatform(filters: QueryFilters): boolean {
  return filters.platform === '1';
}

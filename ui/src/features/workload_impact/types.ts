export type BoardStatus = 'green' | 'amber' | 'red';

export interface BoardIncident {
  id: number;
  title: string;
  severity: string;
  count: number;
}
export interface BoardApp {
  app_name: string;
  workload_type: 'dashboard' | 'prod_app';
  queries: number;
  failures: number;
  last_query_at: string | null;
  status: BoardStatus;
  incidents: BoardIncident[];
}
export interface ImpactIncident extends Record<string, unknown> {
  id: number;
  severity: string;
  title: string;
  status: string;
  detail: { failure_count?: number; affected_users?: string[]; tables?: string[]; sample_query_id?: string } | null;
  opened_at: string;
  last_seen_at: string;
  count: number;
}
export interface ListResponse<T> {
  items: T[];
  total: number;
}
export interface AppWindow extends Record<string, unknown> {
  error_code: string;
  window_start: string;
  failures: number;
  users: string[];
  tables: string[];
}
export interface AppDetail {
  app_name: string;
  status: BoardStatus;
  queries_last_hour: number;
  failures_last_hour: number;
  incidents: ImpactIncident[];
  windows: AppWindow[];
}

export const STATUS_TONE: Record<BoardStatus, string> = { green: 'success', amber: 'warn', red: 'danger' };

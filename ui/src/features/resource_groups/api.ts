import { api } from '../../shell/api';

export const POLICIES = ['fair', 'weighted', 'weighted_fair', 'query_priority'] as const;
export const QUERY_TYPES = [
  'SELECT', 'EXPLAIN', 'DESCRIBE', 'INSERT', 'UPDATE', 'MERGE', 'DELETE', 'ANALYZE', 'DATA_DEFINITION', 'ALTER_TABLE_EXECUTE', 'EXECUTE',
] as const;

export interface Group {
  id?: number;
  name: string;
  soft_memory_limit: string | null;
  hard_concurrency_limit: number;
  soft_concurrency_limit: number | null;
  max_queued: number;
  scheduling_policy: string | null;
  scheduling_weight: number | null;
  jmx_export: boolean | null;
  soft_cpu_limit: string | null;
  hard_cpu_limit: string | null;
  children: Group[];
}
export interface GroupsResponse {
  items: Group[];
  total: number;
  created?: number;
  updated?: number;
  deleted?: number;
}
export type Selector = {
  id: number;
  group_id: number;
  group_path: string | null;
  priority: number;
  user_regex: string | null;
  source_regex: string | null;
  client_tags: string[];
  query_type: string | null;
};
export type SelectorDraft = Omit<Selector, 'id' | 'group_path'>;
export interface StatusRow {
  path: string;
  group_id: number | null;
  running: number;
  queued: number;
  recent: number;
}
export interface StatusResponse {
  items: StatusRow[];
  total: number;
  active: boolean;
}
export interface SelectorTestInput {
  user?: string | null;
  source?: string | null;
  client_tags: string[];
  query_type?: string | null;
}
export interface SelectorTestResult {
  matched: boolean;
  selector: Selector | null;
  group_id: number | null;
  group_path: string | null;
}

const P = '/resource_groups';

export const rg = {
  groups: () => api.get<GroupsResponse>(`${P}/groups`),
  putGroups: (groups: unknown[], force = false) => api.put<GroupsResponse>(`${P}/groups`, { groups }, force ? { force: 'true' } : undefined),
  selectors: () => api.get<{ items: Selector[]; total: number }>(`${P}/selectors`),
  createSelector: (b: SelectorDraft) => api.post<Selector>(`${P}/selectors`, b),
  updateSelector: (id: number, b: Partial<SelectorDraft>) => api.patch<Selector>(`${P}/selectors/${id}`, b),
  deleteSelector: (id: number) => api.del<{ deleted: number }>(`${P}/selectors/${id}`),
  test: (b: SelectorTestInput) => api.post<SelectorTestResult>(`${P}/selectors/test`, b),
  status: () => api.get<StatusResponse>(`${P}/status`),
};

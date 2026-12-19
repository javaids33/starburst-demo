import { api } from '../../shell/api';

export const WORKLOAD_TYPES = ['adhoc', 'dashboard', 'workflow', 'prod_app', 'unknown'] as const;
export type WorkloadType = (typeof WORKLOAD_TYPES)[number];
export const MATCH_FIELDS = ['source', 'client_tag', 'client_info', 'user', 'user_agent', 'query_type'] as const;
export const MATCH_OPS = ['equals', 'prefix', 'regex', 'contains'] as const;
export const CRITICALITIES = ['low', 'normal', 'high', 'critical'] as const;

export const TYPE_LABEL: Record<WorkloadType, string> = {
  adhoc: 'Ad hoc',
  dashboard: 'Dashboard',
  workflow: 'Workflow',
  prod_app: 'Prod app',
  unknown: 'Unknown',
};

export interface ListResponse<T> {
  items: T[];
  total: number;
}
export type BreakdownRow = {
  bucket: string;
  key: string;
  queries: number;
  cpu_s: number;
  wall_s: number;
};
export type Rule = {
  id: number;
  priority: number;
  name: string;
  workload_type: WorkloadType;
  match_field: (typeof MATCH_FIELDS)[number];
  match_op: (typeof MATCH_OPS)[number];
  pattern: string;
  enabled: boolean;
  criticality: (typeof CRITICALITIES)[number];
};
export type RuleDraft = Omit<Rule, 'id'>;
export type SourceRow = {
  source: string;
  queries: number;
  last_seen: string;
  source_workload_type: WorkloadType;
  rule_id: number | null;
};
export type RuleTestInput = {
  source?: string | null;
  client_tags: string[];
  user?: string | null;
  client_info?: string | null;
  user_agent?: string | null;
  query_type?: string | null;
};
export type RuleTestResult = {
  matched: boolean;
  rule: Rule | null;
  workload_type: WorkloadType;
  app_name: string | null;
  criticality: string;
};

const P = '/workload_classifier';

export const wc = {
  rules: () => api.get<ListResponse<Rule>>(`${P}/rules`),
  breakdown: (groupBy: 'type' | 'app', since: string, bucket: 'hour' | 'day') =>
    api.get<ListResponse<BreakdownRow>>(`${P}/breakdown`, { group_by: groupBy, since, bucket }),
  sources: (since: string) => api.get<ListResponse<SourceRow>>(`${P}/sources`, { since }),
  test: (body: RuleTestInput) => api.post<RuleTestResult>(`${P}/rules/test`, body),
  createRule: (body: RuleDraft) => api.post<Rule>(`${P}/rules`, body),
  updateRule: (id: number, body: Partial<RuleDraft>) => api.patch<Rule>(`${P}/rules/${id}`, body),
  deleteRule: (id: number) => api.del<{ deleted: number }>(`${P}/rules/${id}`),
  reclassify: (days: number) => api.post<{ days: number; reclassified: number }>(`${P}/reclassify`, undefined, { days }),
};

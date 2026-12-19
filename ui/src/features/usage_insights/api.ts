import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export interface JoinCondition {
  condition: string;
  left_column: string;
  right_column: string;
  queries: number;
  users: number;
  last_seen: string | null;
  team_users: string[];
  partner?: string;
}
export interface Partner {
  partner: string;
  queries: number;
  users: number;
  last_seen: string | null;
  team_users: string[];
  conditions: JoinCondition[];
}
export interface FilterPattern {
  column: string;
  predicate: string;
  queries: number;
  users: number;
  last_seen: string | null;
  team_users: string[];
}
export interface ColumnUse {
  column: string;
  queries: number;
  users: number;
}
export interface ToolUse {
  tool: string;
  queries: number;
  users: number;
}
export interface Shape {
  fingerprint: string;
  queries: number;
  users: number;
  last_seen: string | null;
  example: string | null;
  example_raw?: string;
  example_user?: string;
}
export interface Insights {
  fqn: string;
  k: number;
  window_days: number;
  scope: { admin: boolean; teams: string[]; rule: string };
  restricted: boolean;
  summary: { queries: number | null; users: number | null; insufficient_data: boolean };
  partners: Partner[];
  joins: JoinCondition[];
  filters: FilterPattern[];
  columns: ColumnUse[];
  shapes: Shape[];
  tools: ToolUse[];
}
export interface JoinSuggestions {
  left: string;
  right: string;
  k: number;
  items: JoinCondition[];
  total: number;
}
export interface EditorItem {
  label: string;
  insert_text: string;
  detail: string;
  kind: string;
  score: number;
}

export const fqnOf = (t: { catalog: string; schema: string; table: string }) => `${t.catalog}.${t.schema}.${t.table}`.toLowerCase();
export const people = (n: number) => `used by ${n} ${n === 1 ? 'person' : 'people'}`;

export function useInsights(fqn: string, enabled = true) {
  return useQuery({
    queryKey: ['usage_insights', 'table', fqn],
    queryFn: () => api.get<Insights>(`/usage_insights/tables/${fqn}/insights`),
    enabled: enabled && fqn.split('.').length === 3,
    retry: false,
    staleTime: 30_000,
  });
}

export function useJoinSuggestions(left: string, right: string) {
  return useQuery({
    queryKey: ['usage_insights', 'joins', left, right],
    queryFn: () => api.get<JoinSuggestions>('/usage_insights/suggest/joins', { left, right }),
    enabled: left.split('.').length === 3 && right.split('.').length === 3,
    retry: false,
  });
}

export const SCOPES = ['cluster', 'team', 'user'] as const;
export type Scope = (typeof SCOPES)[number];

export const KINDS = ['daily_spike', 'daily_budget', 'query_cost', 'monthly_budget_pct'] as const;
export type Kind = (typeof KINDS)[number];

export const KIND_HELP: Record<Kind, string> = {
  daily_spike: 'Projected cost today above N x the trailing 14-day median (N = threshold)',
  daily_budget: 'Cost today above threshold USD',
  query_cost: 'Any query finished in the last hour costing more than threshold USD',
  monthly_budget_pct: 'Team month-to-date cost at or above threshold % of its monthly budget (team scope only)',
};

export interface Rule extends Record<string, unknown> {
  id: number;
  scope: Scope;
  scope_value: string;
  kind: Kind;
  threshold: number;
  enabled: boolean;
}

export interface RuleInput {
  scope: Scope;
  scope_value: string;
  kind: Kind;
  threshold: number;
  enabled: boolean;
}

export interface Alert extends Record<string, unknown> {
  id: number;
  rule_id: number;
  day: string;
  scope_value: string;
  observed: number;
  threshold: number;
  created_at: string;
  scope: Scope;
  kind: Kind;
}

export interface ListResponse<T> {
  items: T[];
  total: number;
}

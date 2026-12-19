export type Scope = 'team' | 'org' | 'external';
export type FlagStatus = 'open' | 'acknowledged' | 'waived';

export type Flag = {
  id: number;
  consumer_id: number | null;
  consumer_label: string;
  fqn: string;
  column_name: string;
  sensitivity: string;
  reason: string;
  first_seen: string;
  last_seen: string;
  status: FlagStatus;
  waiver_reason: string | null;
};

export type PolicyItem = { sensitivity: string; max_audience_scope: Scope };

export interface ListResponse<T> {
  items: T[];
  total: number;
}
export interface PolicyResponse extends ListResponse<PolicyItem> {
  consumers_updated_at: string | null;
}
export const SCOPES: Scope[] = ['team', 'org', 'external'];

/** Wire types for the governance APIs this console consumes (gov_inventory, gov_tags, gov_owner_inference). */

export const CONTACT_FIELDS = ['owner', 'team', 'oncall', 'support_channel'] as const;
export type ContactField = (typeof CONTACT_FIELDS)[number];

export const CONTACT_LABEL: Record<ContactField, string> = {
  owner: 'Owner',
  team: 'Team',
  oncall: 'On-call',
  support_channel: 'Support channel',
};

export const SENSITIVITY_VALUES = ['pii', 'restricted', 'internal', 'public'] as const;

export type NodeKind = 'catalog' | 'schema' | 'table' | 'view' | 'column';

export interface InventoryRow {
  fqn: string;
  level: NodeKind;
  catalog: string;
  schema_name: string | null;
  table_name: string | null;
  column_name: string | null;
  data_type: string | null;
  trino_comment: string | null;
  last_seen_at: string | null;
  dropped: boolean;
}

export interface Items<T> {
  items: T[];
  total: number;
}

export interface EffectiveValue {
  value: string;
  inherited_from: string;
}

export interface EffectiveTag extends EffectiveValue {
  source: string;
}

export interface Effective {
  fqn: string;
  contacts: Partial<Record<ContactField, EffectiveValue>>;
  tags: Record<string, EffectiveTag>;
}

export interface TagRow {
  id: number;
  fqn: string;
  key: string;
  value: string;
  source: string;
  confidence: number | null;
}

export interface TagsWriteResult extends Items<TagRow> {
  skipped?: string[];
}

export type ContactsRow = { fqn: string; source?: string | null } & { [K in ContactField]: string | null };

export interface HistoryRow {
  id: number;
  fqn: string;
  key: string;
  old_value: string | null;
  new_value: string | null;
  actor: string | null;
  source: string | null;
  ts: string;
}

export interface Suggestion {
  id: number;
  fqn: string;
  field: string;
  value: string;
  source: string;
  confidence: number | null;
  rationale: string | null;
  status: string;
  created_at: string;
}

export interface Writer {
  fqn: string;
  user_name: string;
  writes: number;
  last_write_at: string | null;
  groups: string[];
}

export interface DecisionResult {
  applied?: boolean;
  status?: string;
}

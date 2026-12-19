export type ReleaseState = 'draft' | 'planned' | 'approved' | 'scheduled' | 'applying' | 'applied' | 'failed' | 'rolled_back';
export type Risk = 'low' | 'medium' | 'high' | 'critical';
export type StepStatus = 'pending' | 'running' | 'ok' | 'failed' | 'skipped' | 'rolled_back' | 'rollback_failed';

export const STATES: ReleaseState[] = ['draft', 'planned', 'approved', 'scheduled', 'applying', 'applied', 'failed', 'rolled_back'];

export interface Finding {
  severity: 'error' | 'warning' | 'info';
  message: string;
  source?: string;
}

export interface Summary {
  steps?: number;
  errors?: number;
  warnings?: number;
  objects?: number;
  owners?: string[];
  validator?: string;
  downstream_total?: number;
  irreversible?: number;
  by_kind?: Record<string, number>;
  default_catalog?: string;
}

export interface Step {
  id: number;
  idx: number;
  kind: string;
  object_fqn: string | null;
  sql: string;
  risk: Risk;
  findings: Finding[];
  before_text: string;
  after_text: string;
  status: StepStatus;
  error: string | null;
  query_id: string | null;
  rollback_info: { existed?: boolean; snapshot_id?: number | null; rollback_sql?: string[]; irreversible?: boolean; note?: string } | null;
}

export interface Downstream {
  fqn: string;
  kind: string;
  distance: number;
  owner?: string | null;
  team?: string | null;
  queries_7d?: number;
  last_read?: string | null;
}

export interface ImpactObject {
  fqn: string;
  kinds: string[];
  exists: boolean;
  new?: boolean;
  risk: Risk;
  reasons: string[];
  queries_7d: number;
  queries_30d: number;
  users_7d: number;
  last_read: string | null;
  downstream: Downstream[];
  downstream_total: number;
  consumers: { name: string; kind: string; owner?: string | null; last_seen?: string | null; discovered?: boolean }[];
  owners: string[];
  contacts: Record<string, string>;
  impact_note?: string;
}

export interface ReleaseEvent {
  id: number;
  ts: string;
  actor: string | null;
  event: string;
  detail: string;
}

export interface Release {
  id: number;
  name: string;
  description: string;
  target_env: string;
  catalog: string | null;
  source_kind: 'ddl' | 'catalog_json' | 'diff';
  source?: Record<string, unknown>;
  state: ReleaseState;
  risk: Risk | null;
  summary: Summary;
  impact?: ImpactObject[];
  window_start: string | null;
  schedule_id: string | null;
  apply_count: number;
  created_by: string | null;
  approved_by: string | null;
  approved_at: string | null;
  planned_at: string | null;
  applied_at: string | null;
  finished_at: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
  steps?: Step[];
  events?: ReleaseEvent[];
  can_admin?: boolean;
  plan_error?: string;
}

export interface ReleaseList {
  items: Release[];
  total: number;
  counts: Record<string, number>;
  can_admin: boolean;
}

export interface Meta {
  user: string;
  can_admin: boolean;
  services: Record<string, boolean>;
}

export interface DiffItem {
  idx: number;
  kind: string;
  object_fqn: string | null;
  sql: string;
  before: string;
  after: string;
  unified: string;
}

export interface CreateBody {
  name: string;
  description: string;
  target_env: string;
  catalog: string | null;
  source_kind: 'ddl' | 'catalog_json' | 'diff';
  source: Record<string, unknown>;
}

export type RunState =
  | 'planned'
  | 'canary'
  | 'promoting'
  | 'watching'
  | 'succeeded'
  | 'rolled_back'
  | 'failed'
  | 'aborted';

export type RolloutPolicy = {
  probe_sql: string[];
  probe_interval_s: number;
  watch_minutes: number;
  max_error_rate: number;
  max_p95_wall_ratio: number;
  min_samples: number;
};

export type RolloutCheck = {
  ts: string;
  phase: string;
  probe_sql: string | null;
  ok: boolean;
  wall_ms: number | null;
  error: string | null;
  error_rate: number | null;
  p95_wall_s: number | null;
};

export type RolloutRun = {
  id: number;
  catalog: string;
  connector: string | null;
  from_version: number | null;
  to_version: number | null;
  state: RunState;
  policy: Partial<RolloutPolicy>;
  /** secrets are shown as "****" by the API */
  props: Record<string, unknown>;
  note: string | null;
  requested_by: string | null;
  started_at: string;
  phase_started_at: string;
  last_check_at: string | null;
  finished_at: string | null;
  reason: string | null;
  checks?: RolloutCheck[];
};

export type RolloutList = { items: RolloutRun[]; total: number };

export type ConnectorField = {
  key: string;
  label: string;
  type: string;
  secret: boolean;
  required: boolean;
  default: unknown;
};

export type ConnectorTemplate = {
  id: string;
  connector: string;
  label: string;
  fields: ConnectorField[];
};

export type CatalogListItem = {
  name: string;
  connector: string | null;
  live: boolean;
  managed: boolean;
  read_only: boolean;
  desired_state: string | null;
  current_version: number | null;
  drift: string;
};

export type CatalogListResponse = { items: CatalogListItem[]; total: number };

export type CatalogDefinition = {
  name: string;
  connector: string;
  current_version: number;
  managed: boolean;
  desired_state: string;
  properties: Record<string, unknown>;
};

export type CreateRolloutBody = {
  catalog: string;
  properties: Record<string, string>;
  policy: RolloutPolicy;
  note?: string | null;
};

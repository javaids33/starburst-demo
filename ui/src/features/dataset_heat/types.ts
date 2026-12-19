export const RATINGS = ['hot', 'warm', 'cool', 'cold', 'dormant'] as const;
export type Rating = (typeof RATINGS)[number];

export interface Dataset {
  fqn: string;
  catalog: string;
  schema: string;
  name: string;
  kind: 'table' | 'view' | 'mv';
  origin: 'native' | 'dbt' | 'mv' | 'federated';
  rating: Rating;
  history_limited: boolean;
  reads_7d: number;
  reads_30d: number;
  reads_90d: number;
  users_30d: number;
  users_90d: number;
  tools_30d: number;
  tools_90d: number;
  tools: string[];
  writer_tools: string[];
  pipeline_only: boolean;
  last_read_at: string | null;
  last_write_at: string | null;
  idle_days: number | null;
  never_read: boolean;
  storage_bytes: number | null;
  owner: string | null;
  team: string | null;
  keep: boolean;
  certified: boolean;
  status: 'keep' | 'deprecated' | 'scheduled_drop' | null;
  dependents: string[];
}

export interface Blocker {
  kind: string;
  severity: 'hard' | 'soft';
  message: string;
}

export interface Candidate extends Dataset {
  idle_days_effective: number;
  blockers: Blocker[];
  safe: boolean;
  soft_warnings: number;
  storage_usd_month: number;
  refresh_usd_30d: number;
}

export interface SchemaCell {
  fqn: string;
  name: string;
  rating: Rating;
  reads_30d: number;
}
export interface SchemaHeat {
  catalog: string;
  schema: string;
  total: number;
  bytes: number;
  counts: Record<Rating, number>;
  cells: SchemaCell[];
}
export interface Overview {
  total: number;
  counts: Record<Rating, number>;
  bytes: Record<Rating, number>;
  total_bytes: number;
  kinds: Record<string, number>;
  origins: Record<string, number>;
  by_schema: SchemaHeat[];
  top_hot: { fqn: string; reads_7d: number; users_30d: number; tools_30d: number; owner: string | null }[];
  history_days: number;
  sources: Record<string, boolean>;
  thresholds: { hot_reads_7d: number; warm_reads_30d: number; cool_days: number; cold_days: number };
}

export interface CleanupSummary {
  idle_days: number;
  candidates: number;
  safe: number;
  blocked: number;
  reclaim_bytes: number;
  reclaim_usd_month: number;
  all_bytes: number;
  refresh_usd_30d: number;
  currency: string;
  history_days: number;
  history_warning: string | null;
}
export interface CleanupResponse {
  items: Candidate[];
  total: number;
  summary: CleanupSummary;
}
export interface ListResponse {
  items: Dataset[];
  total: number;
  history_days: number;
}

export interface DatasetDetail extends Dataset {
  blockers: Blocker[];
  safe: boolean;
  series: { day: string; reads: number; writes: number }[];
  top_users: { user_name: string; reads: number; last_read_at: string | null }[];
  top_tools: { tool: string; reads: number; writes: number }[];
  dependents_detail: { fqn: string; rating: Rating | null; kind: string | null; reads_30d: number | null }[];
  actions: { action: string; actor: string; created_at: string }[];
}

export interface ActionResult {
  action: string;
  results: { fqn: string; ok: boolean; error?: string; planned_for?: string; release_id?: number | string }[];
  release: { id?: number | string } | null;
  mode: 'release' | 'tag_only' | null;
}

export type ActionName = 'deprecate' | 'undeprecate' | 'keep' | 'notify' | 'schedule_drop';

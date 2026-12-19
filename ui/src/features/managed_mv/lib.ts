/** Pure helpers for the managed MV UI (no React, no fetch). Shapes follow docs/features/managed_mv_api.md. */

export type RefreshMode = 'replace' | 'append_incremental';

/** Type aliases (not interfaces) so they satisfy DataTable's Row index signature. */
export type Mv = {
  id: number;
  catalog: string;
  schema_name: string;
  name: string;
  definition_sql: string;
  refresh_mode: RefreshMode;
  incremental_key: string | null;
  owner: string | null;
  team: string | null;
  description: string | null;
  depends_on: string[];
  live_version: number | null;
  job_id: string | null;
  keep_versions: number;
  created_at: string;
  updated_at: string;
  trust?: Trust;
  last_refresh?: LastRefresh | null;
  trust_verdict?: TrustVerdict;
  next_refresh_at?: string | null;
  last_refreshed_at?: string | null;
};

/** Latest managed_mv_refreshes row (any state), as embedded in the list/detail view. */
export type LastRefresh = {
  id?: number | string;
  state: string;
  started_at: string | null;
  finished_at: string | null;
  rows_written?: number | null;
  error: string | null;
};

export type TrustVerdict = 'trustworthy' | 'manual' | 'refreshing' | 'stale' | 'failing';

/** Server-computed trust block (api managed_mv/trust.py). */
export type Trust = {
  verdict: TrustVerdict;
  label: string;
  summary: string;
  reasons: string[];
  age_s: number | null;
  last_refreshed_at: string | null;
  last_refresh_state: string | null;
  serving_version: number | null;
  sources_changed: boolean | null;
  next_refresh_at: string | null;
  next_refresh_in_s: number | null;
  overdue: boolean;
  sla_state: string | null;
  next_refresh_source: { type: 'mv' | 'dag'; name: string; dag?: string; cron: string; timezone: string } | null;
};

export const TRUST_TONE: Record<TrustVerdict, 'success' | 'info' | 'warn' | 'danger'> = {
  trustworthy: 'success',
  manual: 'info',
  refreshing: 'info',
  stale: 'warn',
  failing: 'danger',
};

export type Refresh = {
  id: string;
  mv_id: number;
  job_run_id: string | null;
  state: string;
  started_at: string | null;
  finished_at: string | null;
  physical_table: string | null;
  source_snapshots: Record<string, unknown> | null;
  rows_written: number | null;
  error: string | null;
  duration_s: number | null;
};

/** Snapshot ids are int64: the API sends them as strings; never parse them into JS numbers. */
export type StalenessSource = { fqn: string; stored: string | null; head: string | null };
export type LastFailure = { at: string | null; error: string | null };
export type Staleness = {
  stale: boolean;
  sources: StalenessSource[];
  last_refreshed_at?: string | null;
  live_version?: number | null;
  last_failure?: LastFailure | null;
};

export type Freshness = 'FRESH' | 'STALE' | 'UNKNOWN';

/** Canonical fqn: lowercase, unquoted, dot-joined (same rule as core.sqlsafe.fqn). */
export function mvFqn(mv: Pick<Mv, 'catalog' | 'schema_name' | 'name'>): string {
  return [mv.catalog, mv.schema_name, mv.name].map((p) => p.toLowerCase()).join('.');
}

/** Detail route for an MV (the module is mounted at workflows/mvs/*). */
export const mvHref = (id: number | string) => `/workflows/mvs/${id}`;

/** The API may return the refresh id as `refresh_id` (the view) or `id`; duration may be missing. */
export function normalizeRefresh(raw: Record<string, unknown>): Refresh {
  const started = (raw.started_at as string | null | undefined) ?? null;
  const finished = (raw.finished_at as string | null | undefined) ?? null;
  const duration =
    typeof raw.duration_s === 'number'
      ? raw.duration_s
      : started && finished
        ? Math.max(0, (Date.parse(finished) - Date.parse(started)) / 1000)
        : null;
  return {
    id: String(raw.id ?? raw.refresh_id ?? ''),
    mv_id: Number(raw.mv_id ?? 0),
    job_run_id: (raw.job_run_id as string | null | undefined) ?? null,
    state: String(raw.state ?? 'UNKNOWN'),
    started_at: started,
    finished_at: finished,
    physical_table: (raw.physical_table as string | null | undefined) ?? (raw.target_fqn as string | null | undefined) ?? null,
    source_snapshots: (raw.source_snapshots as Record<string, unknown> | null | undefined) ?? null,
    rows_written: typeof raw.rows_written === 'number' ? raw.rows_written : null,
    error: (raw.error as string | null | undefined) ?? null,
    duration_s: duration,
  };
}

/** Duration series for the sparkline: finished refreshes only, oldest first. */
export function durationSeries(refreshes: Refresh[], limit = 30): number[] {
  return refreshes
    .filter((r) => r.duration_s != null && r.finished_at)
    .slice()
    .sort((a, b) => Date.parse(a.started_at ?? '0') - Date.parse(b.started_at ?? '0'))
    .slice(-limit)
    .map((r) => r.duration_s as number);
}

/** Banner text when the latest refresh failed: the MV keeps serving its last good version. */
export function failureSummary(s: Staleness | undefined, liveVersion: number | null | undefined): string | null {
  const f = s?.last_failure;
  if (!f) return null;
  const serving = liveVersion ? ` Still serving v${liveVersion} (last good).` : '';
  return `Last refresh failed: ${f.error ?? 'unknown error'}.${serving}`;
}

export function freshnessOf(s: Staleness | undefined): Freshness {
  if (!s) return 'UNKNOWN';
  return s.stale ? 'STALE' : 'FRESH';
}

export const REFRESH_MODE_LABEL: Record<RefreshMode, string> = {
  replace: 'Replace (versioned CTAS + view swap)',
  append_incremental: 'Append incremental',
};

export interface SaveAsMvForm {
  catalog: string;
  schema: string;
  name: string;
  mode: RefreshMode;
  incrementalKey: string;
  owner: string;
  team: string;
  description: string;
  keepVersions: string;
}

const IDENT = /^[a-z_][a-z0-9_]*$/;

/** Returns a validation message, or null when the form can be submitted. */
export function validateSaveAsMv(f: SaveAsMvForm, definition: string): string | null {
  if (!definition.trim()) return 'The definition is empty';
  if (!f.catalog.trim()) return 'Catalog is required';
  if (!f.schema.trim()) return 'Schema is required';
  const name = f.name.trim().toLowerCase();
  if (!name) return 'Name is required';
  if (!IDENT.test(name)) return 'Name must be letters, digits and underscores, starting with a letter or underscore';
  for (const [label, v] of [
    ['Catalog', f.catalog],
    ['Schema', f.schema],
  ] as const) {
    if (!IDENT.test(v.trim().toLowerCase())) return `${label} must be a plain identifier`;
  }
  if (f.mode === 'append_incremental' && !f.incrementalKey.trim()) return 'Incremental key is required for append mode';
  const keep = Number(f.keepVersions || '2');
  if (!Number.isInteger(keep) || keep < 1) return 'Keep versions must be a whole number of at least 1';
  return null;
}

/** Request body for POST /api/v1/managed_mv/mvs. Optional text fields are omitted when blank. */
export function buildSaveAsMvBody(f: SaveAsMvForm, definition: string): Record<string, unknown> {
  const body: Record<string, unknown> = {
    catalog: f.catalog.trim().toLowerCase(),
    schema_name: f.schema.trim().toLowerCase(),
    name: f.name.trim().toLowerCase(),
    definition_sql: definition,
    refresh_mode: f.mode,
    keep_versions: Number(f.keepVersions || '2'),
  };
  if (f.mode === 'append_incremental') body.incremental_key = f.incrementalKey.trim().toLowerCase();
  if (f.owner.trim()) body.owner = f.owner.trim();
  if (f.team.trim()) body.team = f.team.trim();
  if (f.description.trim()) body.description = f.description.trim();
  return body;
}

export const emptySaveAsMvForm = (catalog = '', schema = ''): SaveAsMvForm => ({
  catalog,
  schema,
  name: '',
  mode: 'replace',
  incrementalKey: '',
  owner: '',
  team: '',
  description: '',
  keepVersions: '2',
});

/** Five-field cron check used before the schedule form submits. */
export function validateCron(cron: string): string | null {
  return cron.trim().split(/\s+/).length === 5 ? null : 'Cron must have 5 fields';
}

/** Sort weight for the list: failing first, then stale, refreshing, manual, trustworthy, unknown. */
export const VERDICT_RANK: Record<TrustVerdict | 'unknown', number> = {
  failing: 0, stale: 1, refreshing: 2, manual: 3, trustworthy: 4, unknown: 5,
};

export function verdictRank(v: string | undefined): number {
  return VERDICT_RANK[(v ?? 'unknown') as keyof typeof VERDICT_RANK] ?? VERDICT_RANK.unknown;
}

/** Seconds between start and finish of a refresh, or null when unfinished. */
export function refreshDuration(r: LastRefresh | null | undefined): number | null {
  if (!r?.started_at || !r.finished_at) return null;
  const d = (Date.parse(r.finished_at) - Date.parse(r.started_at)) / 1000;
  return Number.isNaN(d) ? null : Math.max(0, d);
}

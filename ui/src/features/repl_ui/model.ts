/** Shapes follow docs/features/repl_jobs.md, repl_schema_drift.md and repl_reconcile.md. */
export type Page<T> = { items: T[]; total: number };

/** Catalog connectors reachable through JDBC (the usable replication sources). */
export const JDBC_CONNECTORS = ['postgresql', 'mysql', 'mariadb', 'sqlserver', 'oracle', 'clickhouse', 'snowflake', 'redshift', 'singlestore', 'vertica', 'druid', 'ignite', 'phoenix'];
export const isJdbc = (connector: string | null | undefined): boolean => !!connector && JDBC_CONNECTORS.includes(connector);

export type CatalogRow = { name: string; connector?: string | null; managed?: boolean; drift?: string; desired_state?: string | null };
export type TestResult = { ok?: boolean; latency_ms?: number | null; schemas?: string[]; error?: string | null };

export type ReplJob = {
  id: number;
  name: string;
  source_catalog: string;
  src_schema: string;
  src_table: string;
  target_catalog: string;
  target_schema: string;
  target_table: string;
  mode: 'full' | 'incremental';
  pk_columns: string[];
  cursor_column: string | null;
  lookback_seconds: number;
  enabled: boolean;
  paused_reason: string | null;
  watermark?: string | null;
  last_success_at?: string | null;
  last_status?: string | null;
  last_run_at?: string | null;
};

export type ReplRun = {
  id: string;
  job_id: number;
  job_name?: string;
  mode?: string;
  trigger: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  rows_read: number | null;
  rows_written: number | null;
  trino_query_ids: string[] | null;
  error: string | null;
  duration_s?: number | null;
};

export type Schedule = { id: string; target_type: string; target_id: string; cron: string; enabled: boolean };

export type DriftPolicy = { job_id?: number; on_add: 'auto' | 'pause'; on_drop: 'keep' | 'pause'; on_type_change: 'widen' | 'pause' };
export type DriftEvent = { id: number; job_id: number; detected_at: string; change: unknown; action_taken: string | null };

export type ReconcileRun = {
  id: number;
  job_id: number;
  mode: string;
  source_count: number | null;
  target_count: number | null;
  missing_in_target: number | null;
  extra_in_target: number | null;
  extra_keys_sample: unknown;
  applied: boolean;
  ran_at: string;
  error: string | null;
};

export const ACTIVE_STATES = ['queued', 'running', 'started', 'pending'];
export const isActive = (s: string | null | undefined) => ACTIVE_STATES.includes((s ?? '').toLowerCase());

export function jobState(j: Pick<ReplJob, 'enabled' | 'paused_reason'>): string {
  if (!j.enabled) return 'disabled';
  return j.paused_reason ? 'paused' : 'active';
}

/** Seconds since the last successful run, or null when it never succeeded. */
export function lagSeconds(lastSuccessAt: string | null | undefined, now: number = Date.now()): number | null {
  if (!lastSuccessAt) return null;
  const t = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(lastSuccessAt) ? lastSuccessAt : lastSuccessAt + 'Z');
  return Number.isNaN(t) ? null : Math.max(0, (now - t) / 1000);
}

export const CRON_PRESETS = [
  { label: 'None (manual only)', value: '' },
  { label: 'Hourly', value: '0 * * * *' },
  { label: 'Every 15 minutes', value: '*/15 * * * *' },
  { label: 'Daily at 02:00', value: '0 2 * * *' },
  { label: 'Weekly (Mon 02:00)', value: '0 2 * * 1' },
];

export type WizardState = {
  name: string;
  source: string;
  table: string; // source.schema.table
  mode: 'full' | 'incremental';
  pk: string[];
  cursor: string;
  targetSchema: string;
  targetTable: string;
  cron: string;
};

/** Returns an error message or null. */
export function validateWizard(s: WizardState): string | null {
  if (!/^[a-z][a-z0-9_]*$/.test(s.name)) return 'Name: lowercase letters, digits and _, starting with a letter';
  const parts = s.table.split('.');
  if (parts.length !== 3 || parts.some((p) => !p)) return 'Pick a source schema and table';
  if (!s.targetSchema || !s.targetTable) return 'Target schema and table are required';
  if (s.mode === 'incremental') {
    if (s.pk.length === 0) return 'Incremental jobs need at least one primary key column';
    if (!s.cursor) return 'Incremental jobs need a cursor column';
  }
  return null;
}

export function toJobBody(s: WizardState) {
  const [catalog, schema, table] = s.table.split('.');
  return {
    name: s.name,
    source_catalog: catalog,
    src_schema: schema,
    src_table: table,
    target_catalog: 'iceberg',
    target_schema: s.targetSchema,
    target_table: s.targetTable,
    mode: s.mode,
    pk_columns: s.pk,
    cursor_column: s.mode === 'incremental' ? s.cursor : null,
  };
}

/** Read probe run when a job is created, to catch permission errors early. */
export function probeSql(table: string): string {
  const q = table.split('.').map((p) => `"${p.replace(/"/g, '""')}"`).join('.');
  return `SELECT 1 FROM ${q} LIMIT 1`;
}

/** Number from a count cell; tolerates a one-element array. */
export function countValue(v: unknown): number | null {
  const x = Array.isArray(v) ? v[0] : v;
  return typeof x === 'number' ? x : typeof x === 'string' && x !== '' && !Number.isNaN(Number(x)) ? Number(x) : null;
}

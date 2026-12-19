/** Pure helpers for the pod config builder (no React, no I/O). */

export const TENANT_RE = /^[a-z][a-z0-9-]{0,62}$/;
export const DEFAULT_REFRESH_SECONDS = 3;
export const CATALOG = 'iceberg';

export type OutputFormat = 'yaml' | 'compose' | 'helm';
export const FORMATS: { id: OutputFormat; label: string }[] = [
  { id: 'yaml', label: 'Starkey YAML' },
  { id: 'compose', label: 'Docker Compose' },
  { id: 'helm', label: 'Helm values' },
];

export type PodTarget = 'starkey' | 'demo';
export type PodMode = 'read-only' | 'read-write';
export type PodEnvironment = 'dev' | 'staging' | 'prod';

/** Sidecar-level options: the real Starkey env (STARKEY_*) or the example duck-sidecar. */
export interface PodOptions {
  target: PodTarget;
  mode: PodMode;
  environment: PodEnvironment;
  /** comma-separated */
  ownedNamespaces: string;
  /** comma-separated */
  s3Buckets: string;
  starburstHost: string;
  compaction: boolean;
  snapshotExpiry: boolean;
  orphanCleanup: boolean;
  manifestRewrite: boolean;
}

export const DEFAULT_POD: PodOptions = {
  target: 'starkey',
  mode: 'read-only',
  environment: 'dev',
  ownedNamespaces: '',
  s3Buckets: '',
  starburstHost: '',
  compaction: true,
  snapshotExpiry: true,
  orphanCleanup: true,
  manifestRewrite: true,
};

export function splitList(text: string): string[] {
  return text
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean);
}

/** One table in the wizard. `columns: null` means every column (the field is then omitted from the request). */
export interface TableDraft {
  key: string;
  fqn: string;
  alias: string;
  columns: string[] | null;
  filter: string;
}

export interface TableBody {
  schema: string;
  table: string;
  alias?: string;
  columns?: string[];
  filter?: string;
}

export interface GenerateBody {
  tenant: string;
  tables: TableBody[];
  refresh_seconds: number;
  format: OutputFormat;
  target: PodTarget;
  mode: PodMode;
  environment: PodEnvironment;
  owned_namespaces?: string[];
  s3_buckets?: string[];
  starburst_host?: string;
  iceberg?: { compaction: boolean; snapshot_expiry: boolean; orphan_cleanup: boolean; manifest_rewrite: boolean };
}

let seq = 0;
export function newDraft(fqn = ''): TableDraft {
  seq += 1;
  return { key: `t${seq}`, fqn, alias: '', columns: null, filter: '' };
}

/** 'iceberg.demo.t' -> parts; null unless it is exactly three dot-separated segments. */
export function parseFqn(fqn: string): { catalog: string; schema: string; table: string } | null {
  const parts = fqn.split('.');
  if (parts.length !== 3 || parts.some((p) => !p)) return null;
  const [catalog, schema, table] = parts;
  return { catalog, schema, table };
}

/** The alias the sidecar serves the table under: the user's alias, else the table name. */
export function effectiveAlias(draft: TableDraft): string {
  const parsed = parseFqn(draft.fqn);
  return draft.alias.trim() || parsed?.table || '';
}

/** Checkbox toggle. `null` (all columns) becomes an explicit list; a full selection collapses back to null. */
export function toggleColumn(columns: string[] | null, all: string[], column: string): string[] | null {
  const current = columns ?? all;
  const next = current.includes(column) ? current.filter((c) => c !== column) : [...current, column];
  const ordered = all.filter((c) => next.includes(c));
  return ordered.length === all.length ? null : ordered;
}

export function isChecked(columns: string[] | null, column: string): boolean {
  return columns === null || columns.includes(column);
}

/** Builds the request body, or returns the first problem a user must fix before generating. */
export function generateBody(
  tenant: string,
  tables: TableDraft[],
  refreshSeconds: number,
  format: OutputFormat,
  pod: PodOptions = DEFAULT_POD,
): { body: GenerateBody } | { error: string } {
  if (!TENANT_RE.test(tenant)) return { error: 'Tenant must start with a letter and use lowercase letters, digits or hyphens.' };
  if (!Number.isInteger(refreshSeconds) || refreshSeconds < 1 || refreshSeconds > 86400) {
    return { error: 'Refresh interval must be between 1 and 86400 seconds.' };
  }
  if (tables.length === 0) return { error: 'Add at least one table.' };
  const namespaces = splitList(pod.ownedNamespaces);
  const buckets = splitList(pod.s3Buckets);
  const rw = pod.target === 'starkey' && pod.mode === 'read-write';
  if (rw && namespaces.length === 0) return { error: 'Read-write mode needs at least one owned namespace.' };
  if (rw && buckets.length === 0) return { error: 'Read-write mode needs at least one S3 bucket.' };
  if (rw && pod.environment !== 'dev' && !pod.starburstHost.trim()) {
    return { error: 'A Starburst host is required for read-write outside dev.' };
  }
  const out: TableBody[] = [];
  for (const d of tables) {
    const parsed = parseFqn(d.fqn);
    if (!parsed) return { error: 'Pick a table for every row.' };
    if (parsed.catalog !== CATALOG) return { error: `Only ${CATALOG} tables are supported (got ${d.fqn}).` };
    if (d.columns !== null && d.columns.length === 0) return { error: `Select at least one column for ${d.fqn}.` };
    const entry: TableBody = { schema: parsed.schema, table: parsed.table };
    const alias = effectiveAlias(d);
    if (alias !== parsed.table) entry.alias = alias;
    if (d.columns !== null) entry.columns = d.columns;
    const filter = d.filter.trim();
    if (filter) entry.filter = filter;
    out.push(entry);
  }
  const body: GenerateBody = {
    tenant,
    tables: out,
    refresh_seconds: refreshSeconds,
    format,
    target: pod.target,
    mode: pod.mode,
    environment: pod.environment,
  };
  if (pod.target === 'starkey') {
    if (namespaces.length) body.owned_namespaces = namespaces;
    if (buckets.length) body.s3_buckets = buckets;
    if (rw) {
      if (pod.starburstHost.trim()) body.starburst_host = pod.starburstHost.trim();
      body.iceberg = {
        compaction: pod.compaction,
        snapshot_expiry: pod.snapshotExpiry,
        orphan_cleanup: pod.orphanCleanup,
        manifest_rewrite: pod.manifestRewrite,
      };
    }
  }
  return { body };
}

/** Best-effort clipboard write; resolves false when the browser refuses. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard?.writeText(text);
    return true;
  } catch {
    return false;
  }
}

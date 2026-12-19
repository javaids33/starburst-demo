import type { TableRef } from '../../shell/types';

/** Feature id of the API package (feature-detection and route prefix). */
export const API_FEATURE = 'iceberg_metadata';
/** Files below this size count as "small" (matches the API summary). */
export const SMALL_FILE_BYTES = 32 * 1024 * 1024;
export const PAGE_SIZE = 200;

export const KINDS = [
  { id: 'snapshots', label: 'Snapshots' },
  { id: 'history', label: 'History' },
  { id: 'files', label: 'Files' },
  { id: 'partitions', label: 'Partitions' },
  { id: 'manifests', label: 'Manifests' },
  { id: 'refs', label: 'Refs' },
  { id: 'properties', label: 'Properties' },
  { id: 'schema_history', label: 'Schema history' },
  { id: 'metadata_log_entries', label: 'Metadata log' },
  { id: 'entries', label: 'Entries' },
] as const;

export interface MetaColumn {
  name: string;
  type: string;
}
export interface MetaResult {
  columns: MetaColumn[];
  rows: unknown[][];
  backing_table?: string | null;
}
export interface SchemaChange {
  change: 'added' | 'dropped' | 'renamed' | 'type_changed';
  column: string;
  from: string | null;
  to: string | null;
}
export interface SchemaEvent {
  at: string;
  file: string;
  schema_id: number | string | null;
  changes: SchemaChange[];
}
export interface SchemaHistory {
  backing_table?: string | null;
  files_scanned: number;
  current_schema_id: number | string | null;
  last_schema_change_at: string | null;
  events: SchemaEvent[];
}

/** Columns holding 64-bit ids (snapshot ids, sequence numbers): shown as exact text, never number-formatted. */
export function isIdColumn(name: string): boolean {
  return /(^|_)(id|sequence_number)$/.test(name) || name === 'snapshot_id';
}
export interface Summary {
  /** false when the name is a plain view (no Iceberg metadata). */
  iceberg?: boolean;
  reason?: string;
  /** For a managed MV: the live physical table the numbers come from. */
  backing_table?: string | null;
  snapshot_count: number;
  last_commit_at: string | null;
  last_data_commit_at: string | null;
  total_files: number;
  total_bytes: number;
  total_records: number;
  avg_file_bytes: number;
  small_files: number;
  partitions: number;
}
export interface SnapshotDiff {
  snapshot_id: string | number;
  against: string | number | null;
  from: Record<string, string>;
  to: Record<string, string>;
  added: Record<string, string>;
  removed: Record<string, string>;
  changed: Record<string, { from: string; to: string }>;
}

/** API path for a table, e.g. tablePath(t, 'files') -> /iceberg_metadata/c/s/t/files. */
export function tablePath(t: TableRef, suffix: string): string {
  const parts = [t.catalog, t.schema, t.table].map((p) => encodeURIComponent(p));
  return `/${API_FEATURE}/${parts.join('/')}/${suffix}`;
}

/** Turns {columns, rows} into objects keyed by column name. */
export function toObjects(res: MetaResult | undefined): Record<string, unknown>[] {
  if (!res) return [];
  const names = res.columns.map((c) => c.name);
  return res.rows.map((row) => Object.fromEntries(names.map((n, i) => [n, row[i]])));
}

/** Column type hint for DataTable from a Trino type name. */
export function columnKind(trinoType: string): 'number' | 'bytes' | 'time' | 'text' {
  const t = trinoType.toLowerCase();
  if (t.startsWith('timestamp')) return 'time';
  if (/^(tinyint|smallint|integer|bigint|real|double|decimal)/.test(t)) return 'number';
  return 'text';
}

export function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const s = [...values].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

const MB = 1024 * 1024;
export const SIZE_BUCKETS: { label: string; max: number }[] = [
  { label: '<1 MB', max: MB },
  { label: '1-8 MB', max: 8 * MB },
  { label: '8-32 MB', max: 32 * MB },
  { label: '32-128 MB', max: 128 * MB },
  { label: '128-512 MB', max: 512 * MB },
  { label: '>=512 MB', max: Number.POSITIVE_INFINITY },
];

/** Count of files per size bucket, in bucket order. */
export function sizeHistogram(sizes: number[]): { bucket: string; files: number }[] {
  const counts = SIZE_BUCKETS.map(() => 0);
  for (const s of sizes) {
    const i = SIZE_BUCKETS.findIndex((b) => s < b.max);
    counts[i < 0 ? counts.length - 1 : i] += 1;
  }
  return SIZE_BUCKETS.map((b, i) => ({ bucket: b.label, files: counts[i] }));
}

export function isSmallFileMedian(sizes: number[]): boolean {
  const m = median(sizes);
  return m != null && m < SMALL_FILE_BYTES;
}

/** Added-records per snapshot, oldest first (input rows are newest first). */
export function addedRecordsSeries(rows: Record<string, unknown>[]): { snapshot: string; added: number }[] {
  return [...rows]
    .reverse()
    .map((r) => {
      const summary = (r.summary ?? {}) as Record<string, unknown>;
      const added = Number(summary['added-records'] ?? 0);
      return {
        snapshot: String(r.committed_at ?? r.snapshot_id ?? '').slice(0, 19),
        added: Number.isFinite(added) ? added : 0,
      };
    });
}

/** Query that reads a table as of a snapshot, for the SQL editor. */
export function queryAsOfSql(t: TableRef, snapshotId: string | number): string {
  return `SELECT * FROM ${t.catalog}.${t.schema}.${t.table} FOR VERSION AS OF ${snapshotId} LIMIT 100`;
}

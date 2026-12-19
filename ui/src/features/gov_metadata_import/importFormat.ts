import { BASE } from '../../shell/api';

export type ImportFormat = 'yaml' | 'csv';

export const FEATURE_BASE = `${BASE}/gov_metadata_import`;

export interface RowResult {
  line: number;
  fqn: string;
  outcome: 'created' | 'updated' | 'skipped';
  changes: { contacts: Record<string, string>; tags: Record<string, string> };
  protected: string[];
}

export interface ImportError {
  line: number;
  message: string;
}

export interface ImportReport {
  dry_run: boolean;
  total: number;
  created: number;
  updated: number;
  skipped: number;
  errors: ImportError[];
  rows: RowResult[];
}

/** yaml/yml/csv by extension, or null when the upload cannot be imported. */
export function formatFromFilename(name: string): ImportFormat | null {
  const dot = name.lastIndexOf('.');
  if (dot < 0) return null;
  const ext = name.slice(dot + 1).toLowerCase();
  if (ext === 'yaml' || ext === 'yml') return 'yaml';
  if (ext === 'csv') return 'csv';
  return null;
}

export function importUrl(opts: { dryRun: boolean; overwrite: boolean }): string {
  const qs = new URLSearchParams({ dry_run: String(opts.dryRun), overwrite: String(opts.overwrite) });
  return `${FEATURE_BASE}/import?${qs.toString()}`;
}

export function exportUrl(format: ImportFormat): string {
  return `${FEATURE_BASE}/export?format=${format}`;
}

/** Human summary of what one row would write, e.g. "owner=bob, tag sensitivity=pii". */
export function changeSummary(row: RowResult): string {
  const parts = [
    ...Object.entries(row.changes.contacts).map(([k, v]) => `${k}=${v}`),
    ...Object.entries(row.changes.tags).map(([k, v]) => `tag ${k}=${v}`),
  ];
  return parts.length ? parts.join(', ') : '';
}

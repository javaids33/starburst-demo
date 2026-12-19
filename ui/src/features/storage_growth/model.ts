import type { Level, SeriesPoint, TopItem } from './types';

export const DAY_OPTIONS = [7, 30, 90, 365] as const;
export const SMALL_FILE_WARN_RATIO = 0.5;
export const SMALL_FILE_MIN_FILES = 10;

export interface Scope {
  catalog: string;
  schema: string;
  table: string;
}

/** Whether the scope names everything the level needs (catalog; schema for schema/table; table for table). */
export function scopeComplete(level: Level, scope: Scope): boolean {
  if (!scope.catalog) return false;
  if (level === 'catalog') return true;
  if (!scope.schema) return false;
  return level === 'schema' || !!scope.table;
}

/** Query-string params for /series; parts above the chosen level are left out. */
export function seriesParams(level: Level, scope: Scope, days: number): Record<string, string | number> {
  const p: Record<string, string | number> = { level, catalog: scope.catalog, days };
  if (level !== 'catalog') p.schema = scope.schema;
  if (level === 'table') p.table = scope.table;
  return p;
}

export type ChartRow = {
  t: string;
  total_bytes: number;
  small_file_count: number;
  file_count: number;
};

export function chartRows(points: SeriesPoint[]): ChartRow[] {
  return points.map((p) => ({
    t: p.sampled_at.slice(0, 16).replace('T', ' '),
    total_bytes: p.total_bytes,
    small_file_count: p.small_file_count,
    file_count: p.file_count,
  }));
}

/** Latest size and the change across the window (null with fewer than two samples). */
export function windowSummary(points: SeriesPoint[]): { current: number | null; delta: number | null } {
  if (points.length === 0) return { current: null, delta: null };
  const current = points[points.length - 1].total_bytes;
  const delta = points.length < 2 ? null : current - points[0].total_bytes;
  return { current, delta };
}

export function isSmallFileHeavy(item: Pick<TopItem, 'file_count' | 'small_file_ratio'>): boolean {
  return (
    item.small_file_ratio !== null &&
    item.file_count >= SMALL_FILE_MIN_FILES &&
    item.small_file_ratio >= SMALL_FILE_WARN_RATIO
  );
}

export function fmtPercent(ratio: number | null | undefined): string {
  return ratio === null || ratio === undefined ? '-' : `${Math.round(ratio * 100)}%`;
}

export function tableFqn(s: Scope): string {
  return [s.catalog, s.schema, s.table].filter(Boolean).join('.');
}

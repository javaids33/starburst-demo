import { type BreakdownRow, type RuleDraft, WORKLOAD_TYPES, type WorkloadType } from './api';

export interface StackedRow {
  bucket: string;
  label: string;
  [type: string]: string | number;
}

/** 'YYYY-MM-DDTHH:MM:SS+00:00' -> 'YYYY-MM-DD HH:MM' for axis labels. */
export function bucketLabel(bucket: string): string {
  return bucket.replace('T', ' ').slice(0, 16);
}

/** Pivot type breakdown rows into one object per bucket with a count per workload type (stacked bars). */
export function pivotByType(rows: BreakdownRow[]): StackedRow[] {
  const byBucket = new Map<string, StackedRow>();
  for (const r of rows) {
    let row = byBucket.get(r.bucket);
    if (!row) {
      row = { bucket: r.bucket, label: bucketLabel(r.bucket) };
      for (const t of WORKLOAD_TYPES) row[t] = 0;
      byBucket.set(r.bucket, row);
    }
    row[r.key] = Number(row[r.key] ?? 0) + Number(r.queries);
  }
  return [...byBucket.values()].sort((a, b) => (a.bucket < b.bucket ? -1 : a.bucket > b.bucket ? 1 : 0));
}

/** Total queries per workload type across all buckets. */
export function totalsByType(rows: BreakdownRow[]): Record<WorkloadType, number> {
  const out = Object.fromEntries(WORKLOAD_TYPES.map((t) => [t, 0])) as Record<WorkloadType, number>;
  for (const r of rows) {
    if (r.key in out) out[r.key as WorkloadType] += Number(r.queries);
  }
  return out;
}

export type AppTotal = {
  app: string;
  queries: number;
  cpu_s: number;
  wall_s: number;
};

/** Collapse per-bucket app rows into one row per app, busiest first. */
export function totalsByApp(rows: BreakdownRow[]): AppTotal[] {
  const m = new Map<string, AppTotal>();
  for (const r of rows) {
    const cur = m.get(r.key) ?? { app: r.key, queries: 0, cpu_s: 0, wall_s: 0 };
    cur.queries += Number(r.queries);
    cur.cpu_s += Number(r.cpu_s);
    cur.wall_s += Number(r.wall_s);
    m.set(r.key, cur);
  }
  return [...m.values()].sort((a, b) => b.queries - a.queries || a.app.localeCompare(b.app));
}

/** Client-side checks that mirror the API rules (the API stays the authority). */
export function draftErrors(d: RuleDraft): string[] {
  const errs: string[] = [];
  if (!d.name.trim()) errs.push('Name is required.');
  if (!d.pattern.trim()) errs.push('Pattern is required.');
  if (!Number.isInteger(d.priority)) errs.push('Priority must be a whole number.');
  if (d.match_op === 'regex') {
    try {
      new RegExp(d.pattern);
    } catch (e) {
      errs.push(`Invalid regex: ${(e as Error).message}`);
    }
  }
  return errs;
}

export const EMPTY_DRAFT: RuleDraft = {
  priority: 100,
  name: '',
  workload_type: 'adhoc',
  match_field: 'source',
  match_op: 'equals',
  pattern: '',
  enabled: true,
  criticality: 'normal',
};

/** Case-insensitive substring match on a text field. */
export function matchesText(value: string, q: string): boolean {
  const needle = q.trim().toLowerCase();
  return !needle || value.toLowerCase().includes(needle);
}

/** Filter sources by type and text, classified (non-unknown) sources first, then busiest. */
export function filterSources<R extends { source: string; queries: number; source_workload_type: string }>(
  rows: R[],
  type: string,
  q: string,
): R[] {
  const rank = (r: R) => (r.source_workload_type === 'unknown' ? 1 : 0);
  return rows
    .filter((r) => (!type || r.source_workload_type === type) && matchesText(r.source, q))
    .sort((a, b) => rank(a) - rank(b) || Number(b.queries) - Number(a.queries) || a.source.localeCompare(b.source));
}

/** Sources and query counts per workload type, with the top source names. */
export function sourcesByType<R extends { source: string; queries: number; source_workload_type: string }>(
  rows: R[],
): Record<string, { sources: number; queries: number; names: string[] }> {
  const out: Record<string, { sources: number; queries: number; names: string[] }> = {};
  for (const r of [...rows].sort((a, b) => Number(b.queries) - Number(a.queries))) {
    const e = (out[r.source_workload_type] ??= { sources: 0, queries: 0, names: [] });
    e.sources += 1;
    e.queries += Number(r.queries);
    e.names.push(r.source);
  }
  return out;
}

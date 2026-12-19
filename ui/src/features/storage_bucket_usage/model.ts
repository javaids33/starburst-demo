import type { SeriesPoint } from './types';

export const DAY_OPTIONS = [7, 30, 90, 365] as const;

export type ChartRow = { t: string; total_bytes: number; object_count: number };

export function chartRows(points: SeriesPoint[]): ChartRow[] {
  return points.map((p) => ({
    t: p.sampled_at.slice(0, 16).replace('T', ' '),
    total_bytes: p.total_bytes,
    object_count: p.object_count,
  }));
}

/** Latest size and the change across the window (null with fewer than two samples). */
export function windowSummary(points: SeriesPoint[]): { current: number | null; delta: number | null } {
  if (points.length === 0) return { current: null, delta: null };
  const current = points[points.length - 1].total_bytes;
  return { current, delta: points.length < 2 ? null : current - points[0].total_bytes };
}

export function seriesParams(bucket: string, prefix: string, days: number): Record<string, string | number> {
  const p: Record<string, string | number> = { bucket, days };
  if (prefix.trim()) p.prefix = prefix.trim();
  return p;
}

export function signedBytes(delta: number | null, fmt: (n: number) => string): string {
  return delta === null ? '-' : `${delta >= 0 ? '+' : '-'}${fmt(Math.abs(delta))}`;
}

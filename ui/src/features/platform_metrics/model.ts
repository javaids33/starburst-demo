import { fmtBytes, fmtDuration, fmtNumber } from '../../shell/components';
import type { Point } from './types';

export const SEED_SUFFIX = '__seed';

/**
 * Split a series into a live and a seeded line. A point keeps its value in `key` when live and in `key__seed` when it is
 * simulated; the last live/seeded point is repeated on the other key so the lines join without a visual gap.
 */
export function splitSeeded(data: Point[], keys: string[]): Point[] {
  return data.map((p, i) => {
    const out: Point = { ...p };
    for (const k of keys) {
      const v = p[k];
      if (p.simulated) {
        out[k] = null;
        out[k + SEED_SUFFIX] = v;
      } else {
        out[k + SEED_SUFFIX] = null;
      }
      const next = data[i + 1];
      if (p.simulated && next && !next.simulated) out[k] = v; // seeded -> live joint
    }
    return out;
  });
}

export const hasSeeded = (data: Point[] | undefined): boolean => !!data?.some((p) => p.simulated);

export const pct = (v: number | null | undefined, digits = 1): string => (v == null ? '-' : `${(v * 100).toFixed(digits)}%`);
export const pctNum = (v: number | null | undefined, digits = 1): string => (v == null ? '-' : `${v.toFixed(digits)}%`);

/** Seconds with millisecond precision below a second: 0.00052 -> '0.5ms'. */
export function fmtSecs(s: number | null | undefined): string {
  if (s == null) return '-';
  if (s < 0.001) return `${(s * 1000).toFixed(2)}ms`;
  if (s < 1) return `${(s * 1000).toFixed(s < 0.01 ? 1 : 0)}ms`;
  return fmtDuration(s);
}

export const fmtInt = (n: number | null | undefined): string => fmtNumber(n);
export const fmtBig = (n: number | null | undefined): string => fmtNumber(n, { compact: true });
export const bytes = (n: number | null | undefined): string => fmtBytes(n);

export function shortSql(sql: string | null | undefined, n = 90): string {
  const s = (sql ?? '').replace(/\s+/g, ' ').trim();
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

/** Heat-map cell colour: opacity scales with the share of the maximum. */
export function heatShade(v: number, max: number): string {
  return v > 0 ? `color-mix(in srgb, var(--accent) ${Math.round(15 + (v / Math.max(max, 1e-9)) * 85)}%, transparent)` : 'transparent';
}

export const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

export const WINDOWS: { label: string; days: number }[] = [
  { label: '24 hours', days: 1 },
  { label: '7 days', days: 7 },
  { label: '30 days', days: 30 },
  { label: '90 days', days: 90 },
];

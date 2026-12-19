/** Pure calendar helpers: timezone-aware ranges and bucketing. No React. */

export type CalState = 'planned' | 'fired' | 'succeeded' | 'failed' | 'skipped';
export type View = 'day' | 'week' | 'month';

export interface Occurrence {
  schedule_id: string;
  name: string;
  target_type: string;
  start: string;
  end: string;
  state: CalState;
  /** Server-collapsed per-hour summary: number of runs this item stands for. */
  count?: number;
  collapsed?: boolean;
}
export interface Conflict {
  start: string;
  end: string;
  concurrency: number;
  schedule_ids: string[];
  names: string[];
}
export interface Detected {
  fingerprint: string;
  interval_s: number;
  suggested_cron: string | null;
  sample_sql: string | null;
  user: string | null;
  source?: string | null;
  runs?: number;
}
export interface ListOf<T> {
  items: T[];
  total: number;
}

export const COLLAPSE_PER_HOUR = 20;
export const HOUR_MS = 3_600_000;
export const DAY_MS = 24 * HOUR_MS;

export const COMMON_TIMEZONES = [
  'UTC', 'America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles', 'America/Sao_Paulo',
  'Europe/London', 'Europe/Paris', 'Europe/Berlin', 'Asia/Dubai', 'Asia/Kolkata', 'Asia/Singapore', 'Asia/Tokyo',
  'Australia/Sydney',
];

export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

export interface Parts {
  y: number;
  m: number; // 0-based
  d: number;
  h: number;
  min: number;
  dow: number; // 0 = Sunday
}

const DOW: Record<string, number> = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };

export function partsIn(ms: number, tz: string): Parts {
  const f = new Intl.DateTimeFormat('en-US', {
    timeZone: tz, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric',
    weekday: 'short',
  });
  const o: Record<string, string> = {};
  for (const p of f.formatToParts(new Date(ms))) o[p.type] = p.value;
  return { y: +o.year, m: +o.month - 1, d: +o.day, h: +o.hour % 24, min: +o.minute, dow: DOW[o.weekday] ?? 0 };
}

/** Offset (ms) of `tz` from UTC at instant `ms`. */
export function tzOffset(ms: number, tz: string): number {
  const p = partsIn(ms, tz);
  return Date.UTC(p.y, p.m, p.d, p.h, p.min) - Math.floor(ms / 60000) * 60000;
}

/** UTC instant (ms) of local wall time y-m-d h:00 in `tz` (m 0-based; overflow normalises like Date.UTC). */
export function zonedToUtc(y: number, m: number, d: number, tz: string, h = 0): number {
  const guess = Date.UTC(y, m, d, h);
  let t = guess - tzOffset(guess, tz);
  t = guess - tzOffset(t, tz);
  return t;
}

export function startOfDay(ms: number, tz: string): number {
  const p = partsIn(ms, tz);
  return zonedToUtc(p.y, p.m, p.d, tz);
}

export interface Range {
  from: number;
  to: number;
}

/** Visible range for the anchor instant. Week starts Sunday; month covers whole weeks. */
export function rangeFor(view: View, anchor: number, tz: string): Range {
  const p = partsIn(anchor, tz);
  if (view === 'day') return { from: zonedToUtc(p.y, p.m, p.d, tz), to: zonedToUtc(p.y, p.m, p.d + 1, tz) };
  if (view === 'week') {
    return { from: zonedToUtc(p.y, p.m, p.d - p.dow, tz), to: zonedToUtc(p.y, p.m, p.d - p.dow + 7, tz) };
  }
  const first = new Date(Date.UTC(p.y, p.m, 1)).getUTCDay();
  const days = new Date(Date.UTC(p.y, p.m + 1, 0)).getUTCDate();
  const weeks = Math.ceil((first + days) / 7);
  return { from: zonedToUtc(p.y, p.m, 1 - first, tz), to: zonedToUtc(p.y, p.m, 1 - first + weeks * 7, tz) };
}

/** Rolling window: start of today (local) through the next 7 local days. */
export function rollingWeek(anchor: number, tz: string): Range {
  const p = partsIn(anchor, tz);
  return { from: zonedToUtc(p.y, p.m, p.d, tz), to: zonedToUtc(p.y, p.m, p.d + 7, tz) };
}

export function totalRuns(items: Occurrence[]): number {
  return items.reduce((n, o) => n + (o.count ?? 1), 0);
}

export function shift(view: View, anchor: number, dir: -1 | 1, tz: string): number {
  const p = partsIn(anchor, tz);
  if (view === 'day') return zonedToUtc(p.y, p.m, p.d + dir, tz, 12);
  if (view === 'week') return zonedToUtc(p.y, p.m, p.d + 7 * dir, tz, 12);
  return zonedToUtc(p.y, p.m + dir, 15, tz, 12);
}

/** Local day columns inside a range as [{key, from, to}]. */
export function daysOf(range: Range, tz: string): { key: string; from: number; to: number }[] {
  const out: { key: string; from: number; to: number }[] = [];
  let cur = range.from;
  while (cur < range.to) {
    const p = partsIn(cur + 2 * HOUR_MS, tz); // +2h: stay inside the local day when cur is at 23:00 (DST edge)
    const next = zonedToUtc(p.y, p.m, p.d + 1, tz);
    out.push({ key: `${p.y}-${p.m + 1}-${p.d}`, from: cur, to: Math.min(next, range.to) });
    cur = next;
  }
  return out;
}

export interface Cell {
  key: string;
  items: Occurrence[];
  conflict: number; // peak concurrency of any overlapping conflict, 0 if none
}

export function dayKey(ms: number, tz: string): string {
  const p = partsIn(ms, tz);
  return `${p.y}-${p.m + 1}-${p.d}`;
}
export function hourKey(ms: number, tz: string): string {
  const p = partsIn(ms, tz);
  return `${p.y}-${p.m + 1}-${p.d}T${p.h}`;
}

/** Bucket occurrences (and conflicts) by local hour or local day. */
export function bucket(
  items: Occurrence[], conflicts: Conflict[], tz: string, by: 'hour' | 'day',
): Map<string, Cell> {
  const key = by === 'hour' ? hourKey : dayKey;
  const step = by === 'hour' ? HOUR_MS : DAY_MS;
  const cells = new Map<string, Cell>();
  const get = (k: string): Cell => {
    let c = cells.get(k);
    if (!c) {
      c = { key: k, items: [], conflict: 0 };
      cells.set(k, c);
    }
    return c;
  };
  for (const o of items) get(key(Date.parse(o.start), tz)).items.push(o);
  for (const c of conflicts) {
    const s = Date.parse(c.start);
    const e = Date.parse(c.end);
    const seen = new Set<string>();
    for (let t = s; t < e + step; t += step / 2) {
      const k = key(Math.min(t, e - 1), tz);
      if (seen.has(k)) continue;
      seen.add(k);
      const cell = get(k);
      cell.conflict = Math.max(cell.conflict, c.concurrency);
    }
  }
  return cells;
}

export function stateCounts(items: Occurrence[]): Partial<Record<CalState, number>> {
  const out: Partial<Record<CalState, number>> = {};
  for (const o of items) out[o.state] = (out[o.state] ?? 0) + (o.count ?? 1);
  return out;
}

export function describeInterval(s: number): string {
  if (s % 86400 === 0) return `every ${s / 86400 === 1 ? 'day' : `${s / 86400} days`}`;
  if (s % 3600 === 0) return `every ${s / 3600 === 1 ? 'hour' : `${s / 3600} hours`}`;
  if (s % 60 === 0) return `every ${s / 60} min`;
  return `every ${s}s`;
}

export function fmtTime(ms: number, tz: string, withDate = false): string {
  return new Intl.DateTimeFormat('en-US', {
    timeZone: tz, hourCycle: 'h23', hour: '2-digit', minute: '2-digit',
    ...(withDate ? { month: 'short', day: 'numeric' } : {}),
  }).format(new Date(ms));
}

import { RATINGS, type ActionResult, type Candidate, type Rating } from './types';

export const RATING_COLOR: Record<Rating, string> = {
  hot: 'var(--danger)',
  warm: 'var(--warn)',
  cool: 'var(--info)',
  cold: 'var(--text-muted)',
  dormant: 'var(--border)',
};

export const RATING_HELP: Record<Rating, (t: Thresholds) => string> = {
  hot: (t) => `${t.hot_reads_7d}+ reads in 7 days`,
  warm: (t) => `${t.warm_reads_30d}+ reads in 30 days`,
  cool: (t) => `read within ${t.cool_days} days`,
  cold: (t) => `read within ${t.cold_days} days`,
  dormant: (t) => `no read in ${t.cold_days}+ days or never`,
};

export interface Thresholds {
  hot_reads_7d: number;
  warm_reads_30d: number;
  cool_days: number;
  cold_days: number;
}

export function idleLabel(idle: number | null, neverRead: boolean): string {
  if (neverRead || idle == null) return 'never';
  if (idle < 1) return 'today';
  return `${Math.round(idle)}d ago`;
}

/** Share of the rating mix as a percentage string, for the stacked bars. */
export function pct(n: number, total: number): number {
  return total > 0 ? (n / total) * 100 : 0;
}

export function hotShare(counts: Record<Rating, number>): number {
  const total = RATINGS.reduce((s, r) => s + counts[r], 0);
  return pct(counts.hot + counts.warm, total);
}

/** The cleanup table's selection: only the safe rows can be scheduled for a drop without force. */
export function droppable(items: Candidate[], selected: Set<string>): string[] {
  return items.filter((i) => selected.has(i.fqn) && i.safe).map((i) => i.fqn);
}

export function summarizeResult(r: ActionResult): string {
  const ok = r.results.filter((x) => x.ok).length;
  const bad = r.results.length - ok;
  const how = r.mode === 'release' ? ` in planned release ${String(r.release?.id ?? '')}` : r.mode === 'tag_only' ? ' (tagged only: no releases feature)' : '';
  return `${r.action.replace('_', ' ')}: ${ok} done${bad ? `, ${bad} refused` : ''}${how}`;
}

export function today(plusDays = 0): string {
  const d = new Date(Date.now() + plusDays * 86400_000);
  return d.toISOString().slice(0, 10);
}

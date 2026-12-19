/** Pure graph helpers for the DAG editor (no React). */
export interface Edge {
  from: string;
  to: string;
}

/** Path from `start` to `goal` following edges forward, or null. */
function pathTo(edges: Edge[], start: string, goal: string): string[] | null {
  const next = new Map<string, string[]>();
  edges.forEach((e) => next.set(e.from, [...(next.get(e.from) ?? []), e.to]));
  const seen = new Set<string>();
  const dfs = (n: string, trail: string[]): string[] | null => {
    if (n === goal) return [...trail, n];
    if (seen.has(n)) return null;
    seen.add(n);
    for (const m of next.get(n) ?? []) {
      const r = dfs(m, [...trail, n]);
      if (r) return r;
    }
    return null;
  };
  return dfs(start, []);
}

/** If adding from -> to would close a cycle, returns the cycle path (from, to, ..., from); otherwise null. */
export function wouldCycle(edges: Edge[], from: string, to: string): string[] | null {
  if (from === to) return [from, from];
  const p = pathTo(edges, to, from);
  return p ? [from, ...p] : null;
}

/** Any cycle in the whole graph (used when loading drafts), or null. */
export function findCycle(keys: string[], edges: Edge[]): string[] | null {
  const acc: Edge[] = [];
  for (const e of edges) {
    const c = wouldCycle(acc, e.from, e.to);
    if (c) return c;
    acc.push(e);
  }
  void keys;
  return null;
}

/** Unique node key derived from a job name. */
export function uniqueKey(base: string, taken: Set<string>): string {
  const slug = base.replace(/[^A-Za-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || 'node';
  if (!taken.has(slug)) return slug;
  let i = 2;
  while (taken.has(`${slug}_${i}`)) i++;
  return `${slug}_${i}`;
}

/** Upstream node keys that block the given pending/held nodes (not yet succeeded/skipped). */
export function waitingOn(
  edges: Edge[],
  states: Record<string, string>,
): string[] {
  const blocked = Object.entries(states)
    .filter(([, s]) => s === 'pending' || s === 'held' || s === 'queued')
    .map(([k]) => k);
  const out = new Set<string>();
  for (const e of edges) {
    if (!blocked.includes(e.to)) continue;
    const s = states[e.from];
    if (s && s !== 'succeeded' && s !== 'skipped') out.add(e.from);
  }
  return [...out].sort();
}

/** Topological order (Kahn, ties broken by key). Nodes in cycles are appended last. */
export function topoOrder(keys: string[], edges: Edge[]): string[] {
  const indeg = new Map(keys.map((k) => [k, 0]));
  const next = new Map<string, string[]>();
  for (const e of edges) {
    if (!indeg.has(e.from) || !indeg.has(e.to)) continue;
    indeg.set(e.to, (indeg.get(e.to) ?? 0) + 1);
    next.set(e.from, [...(next.get(e.from) ?? []), e.to]);
  }
  const ready = keys.filter((k) => indeg.get(k) === 0).sort();
  const out: string[] = [];
  while (ready.length) {
    const k = ready.shift() as string;
    out.push(k);
    for (const m of next.get(k) ?? []) {
      indeg.set(m, (indeg.get(m) ?? 1) - 1);
      if (indeg.get(m) === 0) {
        ready.push(m);
        ready.sort();
      }
    }
  }
  return [...out, ...keys.filter((k) => !out.includes(k)).sort()];
}

/** Plain-language summary of what a node waits for. */
export function holdSummary(key: string, edges: Edge[], rule: string, holdUntilFresh: boolean): string {
  const ups = edges.filter((e) => e.to === key).map((e) => e.from);
  const n = ups.length;
  if (n === 0) return holdUntilFresh ? 'No upstreams; held until its inputs are fresh.' : 'No upstreams; starts immediately.';
  const noun = n === 1 ? 'upstream' : 'upstreams';
  const cond =
    rule === 'one_success' ? 'runs when any one succeeds' : rule === 'all_done' ? 'runs once all finish, even if some fail' : 'is held if any fails';
  return `Waits for ${n} ${noun} (${ups.join(', ')}); ${cond}${holdUntilFresh ? '; also held until inputs are fresh' : ''}.`;
}

/** First Trino query id (YYYYMMDD_HHMMSS_NNNNN_xxxxx) mentioned in free text, or null. */
export function queryIdFrom(text: string | null | undefined): string | null {
  const m = /\b\d{8}_\d{6}_\d{5}_[a-z0-9]{5}\b/.exec(text ?? '');
  return m ? m[0] : null;
}

export function ellipsize(s: string, n: number): string {
  return s.length > n ? `${s.slice(0, n - 1)}\u2026` : s;
}

export interface GanttRow {
  id: string;
  start: number;
  end: number;
  state?: string;
}
export interface GanttLayout {
  /** left/width as percent of the compressed axis */
  bars: { id: string; left: number; width: number; durationS: number }[];
  ticks: { pos: number; label: string }[];
  /** compressed idle gaps, as percent position and seconds skipped */
  breaks: { pos: number; skippedS: number }[];
}

/** Lay out bars on a time axis, collapsing idle gaps longer than `gapFrac` of the span into a small break. */
export function ganttLayout(rows: GanttRow[], gapFrac = 0.15, breakMs = 0): GanttLayout {
  if (rows.length === 0) return { bars: [], ticks: [], breaks: [] };
  const min = Math.min(...rows.map((r) => r.start));
  const max = Math.max(...rows.map((r) => r.end));
  const span = Math.max(1, max - min);
  // merge intervals to find idle gaps
  const iv = rows.map((r) => [r.start, r.end] as const).sort((a, b) => a[0] - b[0]);
  const gaps: { from: number; to: number }[] = [];
  let cur = iv[0][1];
  for (const [s, e] of iv.slice(1)) {
    if (s - cur > span * gapFrac) gaps.push({ from: cur, to: s });
    cur = Math.max(cur, e);
  }
  const keep = Math.max(1, breakMs || span * 0.03);
  const skippedBefore = (t: number) =>
    gaps.reduce((acc, g) => (t >= g.to ? acc + (g.to - g.from - keep) : t > g.from ? acc + Math.min(t - g.from, g.to - g.from - keep) : acc), 0);
  const adj = (t: number) => t - min - skippedBefore(t);
  const total = Math.max(1, adj(max));
  const bars = rows.map((r) => {
    const l = adj(r.start);
    const w = Math.max(adj(r.end) - l, 0);
    return { id: r.id, left: (l / total) * 100, width: Math.max((w / total) * 100, 0.8), durationS: (r.end - r.start) / 1000 };
  });
  const ticks: { pos: number; label: string }[] = [];
  const count = 5;
  for (let i = 0; i <= count; i++) {
    const a = (total * i) / count;
    ticks.push({ pos: (a / total) * 100, label: fmtOffset(a) });
  }
  const breaks = gaps.map((g) => ({ pos: (adj(g.from) / total) * 100, skippedS: (g.to - g.from) / 1000 }));
  return { bars, ticks, breaks };
}

export function fmtOffset(ms: number): string {
  const s = Math.round(ms / 1000);
  if (s < 60) return `+${s}s`;
  return `+${Math.floor(s / 60)}m${String(s % 60).padStart(2, '0')}s`;
}

/** Shell tone state for a node-run state (the shell tone table does not know held / upstream_failed). */
export function toneState(state: string | undefined): string | undefined {
  if (state === 'held') return 'WARNING';
  if (state === 'upstream_failed') return 'FAILED';
  return state;
}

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

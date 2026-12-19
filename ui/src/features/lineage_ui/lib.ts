export interface Incident {
  id: number;
  fqn: string;
  kind: string;
  severity: string;
  title: string;
  status: string;
  opened_at: string;
}
export interface RunInfo {
  source: 'job' | 'mv';
  id: number | string;
  name: string;
  state: string;
  at: string | null;
  error: string | null;
}
export interface LNode {
  id: string;
  kind: string;
  last_write_at: string | null;
  last_refreshed_at: string | null;
  owner: string | null;
  team: string | null;
  open_incidents: Incident[];
  last_run_state: string | null;
  last_run: RunInfo | null;
  health_score: number | null;
  serving_version?: number | null;
  versions_collapsed?: number;
}
export interface LEdge {
  src: string;
  dst: string;
  edge_type: string;
  run_count: number;
  last_query_id: string | null;
  stale: boolean;
}
export interface ColumnEdge {
  src_table: string;
  src_col: string;
  dst_table: string;
  dst_col: string;
  edge_type: string;
  transform: string;
}
export interface LGraph {
  root: string;
  nodes: LNode[];
  edges: LEdge[];
  column_edges?: ColumnEdge[];
  truncated: boolean;
}

export const NODE_CAP = 500;
export const GREEN_MIN = 24 * 60;
export const AMBER_MIN = 72 * 60;
export const FAILED_STATES = new Set(['failed', 'error', 'errored', 'timed_out']);

export function ageMinutes(iso: string | null | undefined, now = Date.now()): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : Math.max(0, (now - t) / 60000);
}

/** green < 24h, amber < 72h, grey otherwise or unknown. */
export function freshTone(iso: string | null | undefined, now = Date.now()): 'success' | 'warn' | 'muted' {
  const a = ageMinutes(iso, now);
  if (a == null) return 'muted';
  if (a < GREEN_MIN) return 'success';
  if (a < AMBER_MIN) return 'warn';
  return 'muted';
}

export const isFailed = (n: LNode) =>
  n.open_incidents.length > 0 || (n.last_run_state != null && FAILED_STATES.has(n.last_run_state.toLowerCase()));

/** Stale = a known refresh time older than 72h. */
export const isStale = (n: LNode, now = Date.now()) => {
  const a = ageMinutes(n.last_refreshed_at, now);
  return a != null && a >= AMBER_MIN;
};

export const isBroken = (n: LNode, now = Date.now()) => isFailed(n) || isStale(n, now);

export interface Broken {
  /** broken nodes with no broken ancestor, then the remaining broken nodes */
  causes: string[];
  rootCauses: Set<string>;
  /** every node downstream of a broken node (not itself broken-listed unless also downstream) */
  tinted: Set<string>;
}

export function analyzeBroken(nodes: LNode[], edges: LEdge[], now = Date.now()): Broken {
  const children = new Map<string, string[]>();
  const parents = new Map<string, string[]>();
  for (const e of edges) {
    if (e.src === e.dst) continue;
    (children.get(e.src) ?? children.set(e.src, []).get(e.src)!).push(e.dst);
    (parents.get(e.dst) ?? parents.set(e.dst, []).get(e.dst)!).push(e.src);
  }
  const broken = new Set(nodes.filter((n) => isBroken(n, now)).map((n) => n.id));
  const reach = (start: string[], adj: Map<string, string[]>) => {
    const seen = new Set<string>();
    const stack = [...start];
    while (stack.length) {
      const x = stack.pop()!;
      for (const y of adj.get(x) ?? []) {
        if (seen.has(y)) continue;
        seen.add(y);
        stack.push(y);
      }
    }
    return seen;
  };
  const tinted = reach([...broken], children);
  const rootCauses = new Set<string>();
  for (const b of broken) if (![...reach([b], parents)].some((p) => p !== b && broken.has(p))) rootCauses.add(b);
  const rest = [...broken].filter((b) => !rootCauses.has(b)).sort();
  return { causes: [...[...rootCauses].sort(), ...rest], rootCauses, tinted };
}

export function splitFqn(fqn: string): { catalog: string; schema: string; table: string } | null {
  const p = fqn.split('.');
  return p.length === 3 ? { catalog: p[0], schema: p[1], table: p[2] } : null;
}

export const catalogHref = (fqn: string) => {
  const p = splitFqn(fqn);
  return p ? '/catalogs/' + [p.catalog, p.schema, p.table].map(encodeURIComponent).join('/') : '/catalogs';
};

/** The catalog page shows the table or view definition (DDL / SQL). */
export const definitionHref = (fqn: string) => catalogHref(fqn);

export const editorHref = (fqn: string) => {
  const p = splitFqn(fqn);
  const sql = `SELECT * FROM ${fqn} LIMIT 100`;
  const qs = new URLSearchParams({ sql });
  if (p) {
    qs.set('catalog', p.catalog);
    qs.set('schema', p.schema);
  }
  return '/query?' + qs.toString();
};

export const KIND_ICON: Record<string, string> = { table: '\u25A6', view: '\u25C7', mv: '\u25C8', job: '\u2699', external: '\u2197' };

/** Direct neighbours of a node: what it is built from and what uses it. */
export function neighbours(id: string, nodes: LNode[], edges: LEdge[]): { builtFrom: LNode[]; usedBy: LNode[] } {
  const by = new Map(nodes.map((n) => [n.id, n]));
  const pick = (ids: string[]) =>
    [...new Set(ids)].sort().map((i) => by.get(i)).filter((n): n is LNode => !!n);
  return {
    builtFrom: pick(edges.filter((e) => e.dst === id && e.src !== id).map((e) => e.src)),
    usedBy: pick(edges.filter((e) => e.src === id && e.dst !== id).map((e) => e.dst)),
  };
}

export const shortName = (fqn: string) => fqn.split('.').slice(-1)[0];

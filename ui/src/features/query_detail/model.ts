/** Pure helpers: shape query_events plan data for the detail page. */

export type Obj = Record<string, unknown>;

const UNIT_S: Record<string, number> = { ns: 1e-9, us: 1e-6, 'µs': 1e-6, ms: 1e-3, s: 1, m: 60, h: 3600, d: 86400 };

/** Trino Duration ('324.87us', '1.5m') or a number of milliseconds -> seconds. */
export function parseDuration(v: unknown): number {
  if (typeof v === 'number') return Number.isFinite(v) ? v / 1000 : 0;
  if (typeof v !== 'string') return 0;
  const m = /^\s*([0-9.]+(?:[eE][-+]?\d+)?)\s*([a-zµ]+)\s*$/.exec(v);
  if (!m) return 0;
  const f = UNIT_S[m[2]];
  return f == null ? 0 : parseFloat(m[1]) * f;
}

const UNIT_B: Record<string, number> = { B: 1, kB: 1024, KB: 1024, MB: 1024 ** 2, GB: 1024 ** 3, TB: 1024 ** 4, PB: 1024 ** 5 };
/** Trino DataSize ('749B', '1.5MB') or number -> bytes. */
export function parseSize(v: unknown): number {
  if (typeof v === 'number') return Number.isFinite(v) ? v : 0;
  if (typeof v !== 'string') return 0;
  const m = /^\s*([0-9.]+)\s*([A-Za-z]+)\s*$/.exec(v);
  if (!m) return 0;
  const f = UNIT_B[m[2]];
  return f == null ? 0 : parseFloat(m[1]) * f;
}

const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : typeof v === 'string' && v !== '' && !Number.isNaN(Number(v)) ? Number(v) : 0);

export interface Operator {
  key: string;
  stageId: number | null;
  pipelineId: number | null;
  operatorId: number | null;
  planNodeId: string;
  operatorType: string;
  wall: number;
  cpu: number;
  blocked: number;
  inputRows: number;
  outputRows: number;
  inputBytes: number;
  outputBytes: number;
  drivers: number;
}

/** Accepts the stored array (objects or JSON strings) -> normalised operators. */
export function parseOperators(raw: unknown): Operator[] {
  if (!Array.isArray(raw)) return [];
  const out: Operator[] = [];
  raw.forEach((item, i) => {
    let o: unknown = item;
    if (typeof o === 'string') {
      try {
        o = JSON.parse(o);
      } catch {
        return;
      }
    }
    if (!o || typeof o !== 'object') return;
    const r = o as Obj;
    out.push({
      key: `${r.stageId ?? ''}-${r.pipelineId ?? ''}-${r.operatorId ?? i}-${i}`,
      stageId: r.stageId == null ? null : num(r.stageId),
      pipelineId: r.pipelineId == null ? null : num(r.pipelineId),
      operatorId: r.operatorId == null ? null : num(r.operatorId),
      planNodeId: String(r.planNodeId ?? ''),
      operatorType: String(r.operatorType ?? 'unknown'),
      wall: parseDuration(r.addInputWall) + parseDuration(r.getOutputWall) + parseDuration(r.finishWall),
      cpu: parseDuration(r.addInputCpu) + parseDuration(r.getOutputCpu) + parseDuration(r.finishCpu),
      blocked: parseDuration(r.blockedWall),
      inputRows: num(r.inputPositions),
      outputRows: num(r.outputPositions),
      inputBytes: parseSize(r.inputDataSize),
      outputBytes: parseSize(r.outputDataSize),
      drivers: num(r.totalDrivers),
    });
  });
  return out;
}

export interface PlanNode {
  id: string;
  name: string;
  detail: string;
  fragment: string | null;
  children: PlanNode[];
}

function toNode(raw: unknown, fragment: string | null): PlanNode | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Obj;
  const desc = r.descriptor && typeof r.descriptor === 'object' ? Object.entries(r.descriptor as Obj).filter(([, v]) => v !== '' && v != null).map(([k, v]) => `${k}=${String(v)}`).join(', ') : '';
  const children = (Array.isArray(r.children) ? r.children : []).map((c) => toNode(c, fragment)).filter((c): c is PlanNode => c !== null);
  return { id: String(r.id ?? ''), name: String(r.name ?? r.nodeType ?? '?'), detail: desc, fragment, children };
}

/** json_plan is {fragmentId: node}, a single node, or an array of nodes. */
export function parsePlanTree(jsonPlan: unknown): PlanNode[] {
  if (!jsonPlan || typeof jsonPlan !== 'object') return [];
  if (Array.isArray(jsonPlan)) return jsonPlan.map((n) => toNode(n, null)).filter((n): n is PlanNode => n !== null);
  const o = jsonPlan as Obj;
  if ('name' in o && 'children' in o) {
    const n = toNode(o, null);
    return n ? [n] : [];
  }
  return Object.entries(o)
    .map(([k, v]) => toNode(v, k))
    .filter((n): n is PlanNode => n !== null);
}

export interface PlanRow {
  node: PlanNode;
  depth: number;
  stats: { wall: number; cpu: number; blocked: number; inputRows: number; outputRows: number; operators: string[] } | null;
}

export function flattenPlan(roots: PlanNode[], ops: Operator[]): PlanRow[] {
  const by = new Map<string, Operator[]>();
  for (const o of ops) by.set(o.planNodeId, [...(by.get(o.planNodeId) ?? []), o]);
  const rows: PlanRow[] = [];
  const walk = (n: PlanNode, depth: number) => {
    const list = by.get(n.id);
    rows.push({
      node: n,
      depth,
      stats: list
        ? {
            wall: list.reduce((a, o) => a + o.wall, 0),
            cpu: list.reduce((a, o) => a + o.cpu, 0),
            blocked: list.reduce((a, o) => a + o.blocked, 0),
            inputRows: list.reduce((a, o) => a + o.inputRows, 0),
            outputRows: list.reduce((a, o) => a + o.outputRows, 0),
            operators: [...new Set(list.map((o) => o.operatorType))],
          }
        : null,
    });
    n.children.forEach((c) => walk(c, depth + 1));
  };
  roots.forEach((r) => walk(r, 0));
  return rows;
}

export interface Segment {
  id: 'queued' | 'analysis' | 'planning' | 'execution';
  label: string;
  seconds: number;
  pct: number;
}

export function timingSegments(q: { queued_s?: number | null; analysis_s?: number | null; planning_s?: number | null; execution_s?: number | null }): Segment[] {
  const parts: [Segment['id'], string, number][] = [
    ['queued', 'Queued', q.queued_s ?? 0],
    ['analysis', 'Analysis', q.analysis_s ?? 0],
    ['planning', 'Planning', q.planning_s ?? 0],
    ['execution', 'Execution', q.execution_s ?? 0],
  ];
  const total = parts.reduce((a, p) => a + Math.max(0, p[2]), 0);
  return parts.map(([id, label, s]) => ({ id, label, seconds: s, pct: total > 0 ? (Math.max(0, s) / total) * 100 : 0 }));
}

export interface LineageEdge {
  column: string;
  sources: { table: string; column: string }[];
}
export function parseLineage(l: unknown): { output: string | null; columns: LineageEdge[] } {
  if (!l || typeof l !== 'object') return { output: null, columns: [] };
  const o = l as Obj;
  const cols = Array.isArray(o.columns) ? (o.columns as Obj[]) : [];
  return {
    output: typeof o.output === 'string' ? o.output : null,
    columns: cols.map((c) => ({
      column: String(c.column ?? ''),
      sources: (Array.isArray(c.sources) ? (c.sources as Obj[]) : []).map((s) => ({ table: String(s.table ?? ''), column: String(s.column ?? '') })),
    })),
  };
}

export interface SimilarRun {
  query_id: string;
  end_time: string | null;
  wall_s: number | null;
  state: string | null;
}
export function parseSimilar(d: unknown): SimilarRun[] {
  const arr = Array.isArray(d) ? d : d && typeof d === 'object' && Array.isArray((d as Obj).items) ? ((d as Obj).items as unknown[]) : [];
  return arr.filter((x): x is SimilarRun => !!x && typeof x === 'object' && typeof (x as Obj).query_id === 'string');
}

/** Statement label derived from the SQL (Trino reports CTAS as INSERT). Falls back to the stored type. */
export function statementLabel(sql: unknown, stored: unknown): string | null {
  const fallback = typeof stored === 'string' && stored !== '' ? stored : null;
  if (typeof sql !== 'string') return fallback;
  const t = stripSql(sql).trim().replace(/\s+/g, ' ');
  if (/^create (or replace )?table\b.*\bas\b/i.test(t) && !/^create (or replace )?table\s+(if not exists\s+)?\S+\s*\(/i.test(t)) return 'CREATE TABLE AS';
  if (/^create (or replace )?materialized view\b/i.test(t)) return 'CREATE MATERIALIZED VIEW';
  if (/^create (or replace )?view\b/i.test(t)) return 'CREATE VIEW';
  return fallback;
}

function stripSql(sql: string): string {
  return sql.replace(/--[^\n]*/g, ' ').replace(/\/\*[\s\S]*?\*\//g, ' ');
}

/** Tables named after FROM / JOIN / USING in the SQL, excluding CTE names. Best effort, source 'parsed'. */
export function parseSqlInputTables(sql: unknown): string[] {
  if (typeof sql !== 'string') return [];
  const text = stripSql(sql).replace(/'(?:[^']|'')*'/g, "''");
  const ctes = new Set<string>();
  for (const m of text.matchAll(/(?:\bwith\s+(?:recursive\s+)?|,\s*)("?[\w$]+"?)\s*(?:\([^()]*\))?\s+as\s*\(/gi)) ctes.add(m[1].replace(/"/g, '').toLowerCase());
  const seen = new Set<string>();
  const out: string[] = [];
  const re = /\b(?:from|join)\s+((?:"[^"]+"|[\w$]+)(?:\s*\.\s*(?:"[^"]+"|[\w$]+)){0,2})/gi;
  for (const m of text.matchAll(re)) {
    const name = m[1].replace(/\s+/g, '').replace(/"/g, '');
    if (!name || ctes.has(name.toLowerCase()) || /^(select|unnest|lateral|table|values)$/i.test(name)) continue;
    if (!seen.has(name)) {
      seen.add(name);
      out.push(name);
    }
  }
  return out;
}

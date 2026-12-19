/** Completion logic (framework-free): local fallback, remote autocomplete, extension sources. */
import { api } from '../../shell/api';
import { getCompletionSources } from '../../shell/extensions';
import { isTableContext, parseTables } from './sql';
import { listCatalogs, listColumns, listFunctions, listSchemas, listTables } from './metadata';

export interface Suggestion {
  label: string;
  insertText: string;
  detail?: string;
  kind: 'catalog' | 'schema' | 'table' | 'column' | 'function' | 'keyword';
  /** Server popularity score, when known. */
  score?: number;
}
export interface CompletionEnv {
  catalog?: string;
  schema?: string;
  remote: boolean;
}

const KEYWORDS = [
  'SELECT', 'FROM', 'WHERE', 'GROUP BY', 'ORDER BY', 'LIMIT', 'JOIN', 'LEFT JOIN', 'INNER JOIN', 'ON', 'WITH', 'AS',
  'UNION ALL', 'HAVING', 'DISTINCT', 'CASE WHEN', 'INSERT INTO', 'CREATE TABLE', 'SHOW CATALOGS', 'SHOW SCHEMAS',
  'SHOW TABLES', 'DESCRIBE', 'EXPLAIN',
];

const sug = (label: string, kind: Suggestion['kind'], detail?: string): Suggestion => ({ label, insertText: label, kind, detail });

/** Local fallback: catalogs, schemas, tables after FROM/JOIN, columns after alias., functions. */
export async function localSuggest(sql: string, offset: number, env: Pick<CompletionEnv, 'catalog' | 'schema'>): Promise<Suggestion[]> {
  const before = sql.slice(0, offset);
  const safe = async <T,>(p: Promise<T>, d: T): Promise<T> => {
    try {
      return await p;
    } catch {
      return d;
    }
  };
  // dotted path directly before the cursor: a.b.<cursor>
  const dot = /((?:"[^"]+"|[\w$]+)(?:\.(?:"[^"]+"|[\w$]+))*)\.([\w$]*)$/.exec(before);
  if (dot) {
    const path = dot[1].split('.').map((p) => p.replace(/^"|"$/g, ''));
    if (path.length === 2) {
      return (await safe(listTables(path[0], path[1]), [])).map((t) => sug(t, 'table', `${path[0]}.${path[1]}`));
    }
    if (path.length === 1) {
      const head = path[0];
      const alias = parseTables(sql).find((t) => t.alias.toLowerCase() === head.toLowerCase());
      if (alias) {
        const p = alias.parts;
        const c = p.length === 3 ? p[0] : env.catalog;
        const s = p.length >= 2 ? p[p.length - 2] : env.schema;
        if (c && s) return (await safe(listColumns(c, s, p[p.length - 1]), [])).map((x) => sug(x.name, 'column', x.type));
      }
      const catalogs = await safe(listCatalogs(), []);
      if (catalogs.includes(head)) return (await safe(listSchemas(head), [])).map((x) => sug(x, 'schema', head));
      if (env.catalog) {
        const tables = await safe(listTables(env.catalog, head), []);
        return tables.map((x) => sug(x, 'table', `${env.catalog}.${head}`));
      }
    }
    return [];
  }
  const out: Suggestion[] = [];
  if (isTableContext(before)) {
    for (const c of await safe(listCatalogs(), [])) out.push(sug(c, 'catalog'));
    if (env.catalog) {
      for (const s of await safe(listSchemas(env.catalog), [])) out.push(sug(s, 'schema', env.catalog));
      if (env.schema) for (const t of await safe(listTables(env.catalog, env.schema), [])) out.push(sug(t, 'table', `${env.catalog}.${env.schema}`));
    }
    return out;
  }
  // columns of FROM tables in the statement, then keywords and functions
  for (const t of parseTables(sql).slice(0, 4)) {
    const c = t.parts.length === 3 ? t.parts[0] : env.catalog;
    const s = t.parts.length >= 2 ? t.parts[t.parts.length - 2] : env.schema;
    if (c && s) for (const x of await safe(listColumns(c, s, t.parts[t.parts.length - 1]), [])) out.push(sug(x.name, 'column', x.type));
  }
  for (const k of KEYWORDS) out.push(sug(k, 'keyword'));
  for (const f of (await safe(listFunctions(), [])).slice(0, 400)) out.push(sug(f, 'function'));
  return out;
}

interface RemoteItem {
  kind: Suggestion['kind'];
  label: string;
  insert_text?: string;
  detail?: string;
  score?: number;
}

export async function remoteSuggest(sql: string, offset: number, env: Pick<CompletionEnv, 'catalog' | 'schema'>): Promise<Suggestion[]> {
  const prefix = /[\w$]*$/.exec(sql.slice(0, offset))?.[0] ?? '';
  const items = await api.get<RemoteItem[]>('/autocomplete/suggest', {
    prefix,
    context_sql: sql,
    cursor: offset,
    catalog: env.catalog,
    schema: env.schema,
  });
  return items.map((i) => ({ label: i.label, insertText: i.insert_text ?? i.label, detail: i.detail, kind: i.kind, score: i.score }));
}

/** Registered completion sources (registerCompletionSource) merged in. */
export async function extensionSuggest(sql: string, offset: number, env: Pick<CompletionEnv, 'catalog' | 'schema'>): Promise<Suggestion[]> {
  const prefix = /[\w$]*$/.exec(sql.slice(0, offset))?.[0] ?? '';
  const out: Suggestion[] = [];
  await Promise.all(
    getCompletionSources().map(async (s) => {
      try {
        const items = await s.provide({ sql, prefix, catalog: env.catalog, schema: env.schema, cursor: offset });
        for (const i of items) out.push({ label: i.label, insertText: i.insertText ?? i.label, detail: i.detail, kind: (i.kind as Suggestion['kind']) ?? 'keyword', score: i.score });
      } catch {
        /* a failing source must not break completion */
      }
    }),
  );
  return out;
}

/** Internal physical tables created by managed MVs (name__v4). */
export const isVersionedTable = (label: string): boolean => /__v\d+$/i.test(label);

const SELECT_LIST_RANK: Record<Suggestion['kind'], number> = { column: 0, table: 1, schema: 1, catalog: 1, keyword: 2, function: 3 };
const TABLE_RANK: Record<Suggestion['kind'], number> = { table: 0, schema: 1, catalog: 2, column: 3, keyword: 4, function: 5 };

/** Ranks suggestions: kind by context, then popularity score, internal __vN tables last, then alphabetical. Stable. */
export function rankSuggestions(items: Suggestion[], sql: string, offset: number): Suggestion[] {
  const tableCtx = isTableContext(sql.slice(0, offset));
  const kindRank = tableCtx ? TABLE_RANK : SELECT_LIST_RANK;
  const key = (s: Suggestion): [number, number, number] => [
    kindRank[s.kind] ?? 9,
    s.kind === 'table' && isVersionedTable(s.label) ? 1 : 0,
    -(s.score ?? 0),
  ];
  return items
    .map((s, i) => ({ s, i, k: key(s) }))
    .sort((a, b) => a.k[0] - b.k[0] || a.k[1] - b.k[1] || a.k[2] - b.k[2] || a.s.label.localeCompare(b.s.label) || a.i - b.i)
    .map((x) => x.s);
}

export async function suggest(sql: string, offset: number, env: CompletionEnv): Promise<Suggestion[]> {
  let base: Suggestion[] = [];
  if (env.remote) {
    try {
      base = await remoteSuggest(sql, offset, env);
    } catch {
      base = [];
    }
  }
  if (!base.length) base = await localSuggest(sql, offset, env);
  const ext = await extensionSuggest(sql, offset, env);
  const seen = new Set<string>();
  const merged = [...base, ...ext].filter((s) => {
    const k = `${s.kind}:${s.label}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
  return rankSuggestions(merged, sql, offset);
}

/** Cached catalog metadata (60s) via runSql, used by the tree and the local completion fallback. */
import { runSql } from '../../shell/trino';

const TTL = 60_000;
const cache = new Map<string, { at: number; value: Promise<string[]> }>();

const SRC = { source: 'starkey-internal', clientTags: ['starkey', 'feature:query_editor'], maxRows: 5000 };
const ident = (s: string) => `"${s.replace(/"/g, '""')}"`;
const lit = (s: string) => `'${s.replace(/'/g, "''")}'`;

function cached(key: string, load: () => Promise<string[]>): Promise<string[]> {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < TTL) return hit.value;
  const value = load().catch((e) => {
    cache.delete(key);
    throw e;
  });
  cache.set(key, { at: Date.now(), value });
  return value;
}

async function col0(sql: string): Promise<string[]> {
  const r = await runSql(sql, SRC);
  if (r.error) throw new Error(r.error.message);
  return r.rows.map((x) => String(x[0]));
}

export const listCatalogs = () => cached('c', () => col0('SELECT catalog_name FROM system.metadata.catalogs ORDER BY 1'));
export const listSchemas = (c: string) =>
  cached(`s:${c}`, () => col0(`SELECT schema_name FROM ${ident(c)}.information_schema.schemata ORDER BY 1`));
export const listTables = (c: string, s: string) =>
  cached(`t:${c}.${s}`, () =>
    col0(`SELECT table_name FROM ${ident(c)}.information_schema.tables WHERE table_schema = ${lit(s)} ORDER BY 1`),
  );
export interface ColInfo {
  name: string;
  type: string;
}
const colCache = new Map<string, { at: number; value: Promise<ColInfo[]> }>();
export function listColumns(c: string, s: string, t: string): Promise<ColInfo[]> {
  const key = `${c}.${s}.${t}`;
  const hit = colCache.get(key);
  if (hit && Date.now() - hit.at < TTL) return hit.value;
  const value = runSql(
    `SELECT column_name, data_type FROM ${ident(c)}.information_schema.columns WHERE table_schema = ${lit(s)} AND table_name = ${lit(t)} ORDER BY ordinal_position`,
    SRC,
  )
    .then((r) => {
      if (r.error) throw new Error(r.error.message);
      return r.rows.map((x) => ({ name: String(x[0]), type: String(x[1]) }));
    })
    .catch((e) => {
      colCache.delete(key);
      throw e;
    });
  colCache.set(key, { at: Date.now(), value });
  return value;
}

let fnCache: { at: number; value: Promise<string[]> } | null = null;
export function listFunctions(): Promise<string[]> {
  if (fnCache && Date.now() - fnCache.at < 3_600_000) return fnCache.value;
  const value = runSql('SHOW FUNCTIONS', SRC)
    .then((r) => [...new Set(r.rows.map((x) => String(x[0])))].sort())
    .catch(() => {
      fnCache = null;
      return [] as string[];
    });
  fnCache = { at: Date.now(), value };
  return value;
}

export function clearMetadataCache() {
  cache.clear();
  colCache.clear();
  fnCache = null;
}

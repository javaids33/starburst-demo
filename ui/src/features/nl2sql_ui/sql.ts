/** Pure helpers for the NL-to-SQL panel. */

export const PREVIEW_ROWS = 100;

/** SHOW / DESCRIBE / EXPLAIN cannot be wrapped in a subquery, so they run as written. */
export function isPassthrough(sql: string): boolean {
  return /^\s*(SHOW|DESCRIBE|EXPLAIN)\b/i.test(sql);
}

/**
 * The SQL used by "Run and preview". SELECT and WITH statements are wrapped as
 * SELECT * FROM (<sql>) LIMIT n. The inner SQL goes on its own lines so a trailing
 * line comment cannot swallow the closing parenthesis.
 */
export function previewSql(sql: string, limit: number = PREVIEW_ROWS): string {
  const body = sql.replace(/[\s;]+$/, '').trimStart();
  if (isPassthrough(body)) return body;
  return `SELECT * FROM (\n${body}\n) LIMIT ${limit}`;
}

/** Tables come back from the API as fqn strings or objects; render both as text. */
export function tableLabel(t: unknown): string {
  if (typeof t === 'string') return t;
  if (t && typeof t === 'object') {
    const o = t as Record<string, unknown>;
    if (typeof o.fqn === 'string') return o.fqn;
    const parts = [o.catalog, o.schema, o.table].filter((p) => typeof p === 'string');
    if (parts.length) return parts.join('.');
  }
  return JSON.stringify(t);
}

export function newId(): string {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  } catch {
    /* fall through */
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

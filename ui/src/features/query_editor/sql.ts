/** Pure SQL text helpers: statement splitting, statement-at-cursor, alias parsing, offsets. */

export interface Statement {
  text: string;
  /** offset of the first non-space character of the statement */
  start: number;
  /** offset one past the last character (excludes the ';') */
  end: number;
}

/** Split on ';' outside single/double quotes, -- and block comments, and $$ ... $$ bodies. */
export function splitStatements(sql: string): Statement[] {
  const out: Statement[] = [];
  let segStart = 0;
  let i = 0;
  const n = sql.length;
  const push = (end: number) => {
    const raw = sql.slice(segStart, end);
    const trimmed = raw.trim();
    if (trimmed && !isOnlyComments(trimmed)) {
      const lead = raw.length - raw.trimStart().length;
      out.push({ text: trimmed, start: segStart + lead, end: segStart + lead + trimmed.length });
    }
  };
  while (i < n) {
    const c = sql[i];
    const d = sql[i + 1];
    if (c === "'" || c === '"') {
      i++;
      while (i < n) {
        if (sql[i] === c) {
          if (sql[i + 1] === c) i += 2;
          else break;
        } else i++;
      }
      i++;
    } else if (c === '-' && d === '-') {
      while (i < n && sql[i] !== '\n') i++;
    } else if (c === '/' && d === '*') {
      const e = sql.indexOf('*/', i + 2);
      i = e < 0 ? n : e + 2;
    } else if (c === '$' && d === '$') {
      const e = sql.indexOf('$$', i + 2);
      i = e < 0 ? n : e + 2;
    } else if (c === ';') {
      push(i);
      segStart = i + 1;
      i++;
    } else i++;
  }
  push(n);
  return out;
}

function isOnlyComments(s: string): boolean {
  const stripped = s.replace(/--[^\n]*/g, '').replace(/\/\*[\s\S]*?(\*\/|$)/g, '');
  return stripped.trim() === '';
}

/** The statement containing the cursor (or the nearest preceding one; the first if the cursor is before all). */
export function statementAt(sql: string, offset: number): Statement | null {
  const stmts = splitStatements(sql);
  if (!stmts.length) return null;
  // The cursor belongs to a statement when it lies in [prevEnd+1 .. end(+1 for the ';')].
  for (let k = 0; k < stmts.length; k++) {
    const s = stmts[k];
    const next = stmts[k + 1];
    const limit = next ? next.start : Infinity;
    if (offset <= s.end || offset < limit) {
      // cursor in the gap between statements goes to the previous one unless it's after its ';'
      if (offset <= s.end + 1) return s;
      if (!next) return s;
      if (offset < next.start) {
        const gap = sql.slice(s.end, offset);
        return gap.includes(';') ? next : s;
      }
    }
  }
  return stmts[stmts.length - 1];
}

/** 1-based line/column to 0-based offset. */
export function offsetOf(sql: string, line: number, column: number): number {
  const lines = sql.split('\n');
  let off = 0;
  for (let l = 1; l < line && l <= lines.length; l++) off += lines[l - 1].length + 1;
  return off + Math.max(column - 1, 0);
}

/** 0-based offset to 1-based line/column. */
export function positionOf(sql: string, offset: number): { line: number; column: number } {
  const before = sql.slice(0, Math.max(0, offset));
  const line = before.split('\n').length;
  const column = offset - (before.lastIndexOf('\n') + 1) + 1;
  return { line, column };
}

/** Map a Trino error position (relative to the statement) to a position in the full editor text. */
export function errorPosition(
  fullSql: string,
  stmtStart: number,
  line: number | null | undefined,
  column: number | null | undefined,
): { line: number; column: number } {
  const l = line && line > 0 ? line : 1;
  const c = column && column > 0 ? column : 1;
  const stmtText = fullSql.slice(stmtStart);
  const rel = offsetOf(stmtText, l, c);
  return positionOf(fullSql, stmtStart + rel);
}

export interface TableAlias {
  alias: string;
  /** parts as written: [table] | [schema, table] | [catalog, schema, table] */
  parts: string[];
}

const RESERVED = new Set([
  'where', 'group', 'order', 'limit', 'join', 'inner', 'left', 'right', 'full', 'cross', 'on', 'using',
  'union', 'intersect', 'except', 'having', 'offset', 'fetch', 'natural', 'lateral', 'select', 'with', 'as',
]);

/** Parse `FROM|JOIN a.b.c [AS] x` tables. Tables without alias register under their last part. */
export function parseTables(sql: string): TableAlias[] {
  const out: TableAlias[] = [];
  const re = /\b(?:from|join)\s+((?:"[^"]+"|[A-Za-z_][\w$]*)(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_][\w$]*)){0,2})(?:\s+(?:as\s+)?([A-Za-z_][\w$]*))?/gi;
  let m: RegExpExecArray | null;
  while ((m = re.exec(sql))) {
    const parts = m[1].split('.').map((p) => p.trim().replace(/^"|"$/g, ''));
    const maybe = m[2];
    const alias = maybe && !RESERVED.has(maybe.toLowerCase()) ? maybe : parts[parts.length - 1];
    out.push({ alias, parts });
  }
  return out;
}

export function isTableContext(textBefore: string): boolean {
  return /\b(?:from|join|into|table|describe|analyze)\s+[\w$."]*$/i.test(textBefore);
}

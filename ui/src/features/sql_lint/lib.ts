/** sql_lint helpers: statement splitting, position mapping and the check API call. No React here. */
import { api } from '../../shell/api';
import type { Marker } from '../../shell/extensions';

export interface Statement {
  /** Statement text, without the terminating semicolon. */
  text: string;
  /** Offset of the statement's first character in the source text. */
  start: number;
}

export interface Diagnostic {
  idx: number;
  severity: 'error' | 'warning' | 'info';
  message: string;
  /** 1-based, relative to the statement text. */
  line: number;
  col: number;
}

export interface IoEntry {
  idx: number;
  reads: string[];
  writes: string | null;
}

export interface CheckResult {
  diagnostics: Diagnostic[];
  io: IoEntry[];
}

/**
 * Splits SQL on semicolons that are outside quotes and comments. Blank chunks are kept so that statement
 * indexes match the API's `idx`.
 */
export function splitStatements(sql: string): Statement[] {
  const out: Statement[] = [];
  const n = sql.length;
  let start = 0;
  let i = 0;
  while (i < n) {
    const c = sql[i];
    if (c === "'" || c === '"') {
      i++;
      while (i < n) {
        if (sql[i] === c) {
          if (sql[i + 1] === c) {
            i += 2;
            continue;
          }
          break;
        }
        i++;
      }
      i++;
      continue;
    }
    if (c === '-' && sql[i + 1] === '-') {
      while (i < n && sql[i] !== '\n') i++;
      continue;
    }
    if (c === '/' && sql[i + 1] === '*') {
      const end = sql.indexOf('*/', i + 2);
      i = end < 0 ? n : end + 2;
      continue;
    }
    if (c === ';') {
      out.push({ text: sql.slice(start, i), start });
      start = i + 1;
    }
    i++;
  }
  out.push({ text: sql.slice(start), start });
  return out;
}

/** 1-based line and column of a character offset. */
export function offsetToPos(text: string, offset: number): { line: number; column: number } {
  let line = 1;
  let column = 1;
  const end = Math.min(offset, text.length);
  for (let i = 0; i < end; i++) {
    if (text[i] === '\n') {
      line++;
      column = 1;
    } else {
      column++;
    }
  }
  return { line, column };
}

/** Character index inside `text` of a 1-based (line, col). Clamped to the text. */
export function charIndex(text: string, line: number, col: number): number {
  const lines = text.split('\n');
  let idx = 0;
  for (let i = 0; i < Math.min(Math.max(line, 1) - 1, lines.length); i++) idx += lines[i].length + 1;
  idx += Math.max(0, col - 1);
  return Math.min(idx, text.length);
}

function tokenLength(text: string, start: number): number {
  const m = /^[\w$."]+/.exec(text.slice(start, start + 200));
  return Math.max(1, m ? m[0].length : 1);
}

/**
 * Maps API diagnostics onto Monaco markers in the full document. `stmts` are the statements of the checked
 * text, which starts at `baseOffset` inside `fullSql` (0 unless a selection was checked).
 */
export function toMarkers(diags: Diagnostic[], stmts: Statement[], fullSql: string, baseOffset = 0): Marker[] {
  const markers: Marker[] = [];
  for (const d of diags) {
    const st = stmts[d.idx];
    if (!st) continue;
    const start = baseOffset + st.start + charIndex(st.text, d.line, d.col);
    const a = offsetToPos(fullSql, start);
    const b = offsetToPos(fullSql, start + tokenLength(fullSql, start));
    markers.push({
      startLineNumber: a.line,
      startColumn: a.column,
      endLineNumber: b.line,
      endColumn: b.column,
      message: d.message,
      severity: d.severity,
    });
  }
  return markers;
}

/** POST /api/v1/sql_lint/check. Statements are sent in order; blank ones are skipped by the API. */
export function checkSql(statements: string[], catalog?: string, schema?: string): Promise<CheckResult> {
  return api.post<CheckResult>('/sql_lint/check', { statements, catalog, schema });
}

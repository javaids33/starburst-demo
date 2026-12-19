import type { JobVersion, ParamMap, Statement } from './api';

export const BASE = '/workflows/jobs';
export const MAX_STATEMENTS = 100;

export type KV = { key: number; k: string; v: string };

let counter = 0;
export const nextKey = () => ++counter;

export const kvFromMap = (m: ParamMap | undefined): KV[] =>
  Object.entries(m ?? {}).map(([k, v]) => ({ key: nextKey(), k, v: String(v) }));

/** Duplicate or blank keys are rejected by the caller; later duplicates win here. */
export const kvToMap = (rows: KV[]): ParamMap => {
  const out: ParamMap = {};
  for (const r of rows) if (r.k.trim()) out[r.k.trim()] = r.v;
  return out;
};

/** Plain-text view of a version's statements (used for diffs). */
export function statementsToText(statements: Statement[] | undefined): string {
  return (statements ?? [])
    .map((s, i) => {
      const body = s.kind === 'sql' ? s.sql : `CALL ${s.action}(${JSON.stringify(s.args ?? {})})`;
      return `-- statement ${i + 1} (${s.kind})\n${body}`;
    })
    .join('\n\n');
}

export const versionText = (v: JobVersion | undefined): string => (v ? statementsToText(v.statements) : '');

export const shortId = (id: string) => (id.length > 8 ? id.slice(0, 8) : id);

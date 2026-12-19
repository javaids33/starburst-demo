import type { ParamValue, TemplateParam } from './api';

/** Job names follow the jobs API rule: 1-128 chars of letters, digits, '_', '-' and '.'. */
export const JOB_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;

/** Plain identifiers only: each dotted part must start with a letter or '_'. */
const PART_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

export type FormValues = Record<string, string>;

export const validJobName = (name: string) => JOB_NAME_RE.test(name.trim());

/** Client-side mirror of the server's identifier rule. The server stays the authority. */
export function identifierError(type: TemplateParam['type'], value: string): string | null {
  if (type !== 'identifier' && type !== 'table') return null;
  const parts = value.trim().split('.');
  if (type === 'table' && parts.length !== 3) return 'use catalog.schema.table';
  if (parts.length > 3) return 'use at most three dotted parts';
  return parts.every((p) => PART_RE.test(p)) ? null : 'plain identifiers only (letters, digits, underscore)';
}

export function initialValues(params: TemplateParam[]): FormValues {
  const out: FormValues = {};
  for (const p of params) out[p.name] = p.default === undefined ? '' : String(p.default);
  return out;
}

/** Required parameters that are still blank. */
export function missingRequired(params: TemplateParam[], values: FormValues): string[] {
  return params.filter((p) => p.required && !(values[p.name] ?? '').trim()).map((p) => p.name);
}

/** Values to send: blanks are dropped so server defaults apply; int fields become numbers. */
export function toParams(params: TemplateParam[], values: FormValues): Record<string, ParamValue> {
  const out: Record<string, ParamValue> = {};
  for (const p of params) {
    const raw = (values[p.name] ?? '').trim();
    if (!raw) continue;
    out[p.name] = p.type === 'int' ? Number(raw) : raw;
  }
  return out;
}

export function inputType(type: TemplateParam['type']): 'number' | 'date' | 'text' {
  if (type === 'int') return 'number';
  if (type === 'date') return 'date';
  return 'text';
}

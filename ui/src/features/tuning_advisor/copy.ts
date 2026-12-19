import type { Finding } from './types';

/**
 * SQL the operator can copy for a finding. Mirrors the API's copy_sql():
 * an explicit sql statement wins, otherwise a session property becomes SET SESSION.
 */
export function copySql(f: Pick<Finding, 'suggested_change'>): string | null {
  const ch = f.suggested_change;
  if (!ch) return null;
  if (ch.sql) return String(ch.sql);
  if (ch.kind === 'session_property' && ch.name && ch.to != null) {
    return `SET SESSION ${ch.name} = '${String(ch.to)}'`;
  }
  return null;
}

/** Ordered rows for the evidence drawer: everything except query_id, with readable keys. */
export function evidenceExtras(e: Record<string, unknown>): { key: string; value: string }[] {
  return Object.entries(e)
    .filter(([k]) => k !== 'query_id')
    .map(([k, v]) => ({ key: k.replace(/_/g, ' '), value: v == null ? '-' : typeof v === 'object' ? JSON.stringify(v) : String(v) }));
}

/** Copy text to the clipboard; resolves false when the browser does not allow it. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

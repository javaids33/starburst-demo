import type { SqlMarker } from '../../shell/components';

export type Kind = 'view' | 'routine' | 'snippet';

export interface Asset {
  id: number;
  kind: Kind;
  fqname: string;
  sql: string;
  current_version: number;
  deployed_version: number | null;
  deployed: boolean;
  stale: boolean;
  owner: string | null;
  description: string | null;
  created_at: string;
}

export interface Version {
  asset_id: number;
  version: number;
  sql: string;
  author: string | null;
  ts: string;
  note: string | null;
}

export interface Diagnostic {
  idx: number;
  severity: 'error' | 'warning' | 'info';
  message: string;
  line: number;
  col: number;
}

export interface ValidateResult {
  ok: boolean;
  diagnostics: Diagnostic[];
}

export const KIND_LABEL: Record<Kind, string> = { view: 'View', routine: 'Routine', snippet: 'Snippet' };

export const ROUTINE_CATALOGS = ['memory'];

/** The SQL the API validates for a view is wrapped as CREATE OR REPLACE VIEW ... AS\n<sql>: one line is added. */
export function toMarkers(diags: Diagnostic[], kind: Kind): SqlMarker[] {
  const offset = kind === 'view' ? 1 : 0;
  return diags.map((d) => {
    const line = Math.max(1, d.line - offset);
    return { startLine: line, startColumn: d.col, endLine: line, endColumn: d.col + 1, message: d.message, severity: d.severity };
  });
}

export function deployState(a: Pick<Asset, 'kind' | 'deployed' | 'stale'>): string {
  if (a.kind === 'snippet') return 'n/a';
  if (!a.deployed) return 'not deployed';
  return a.stale ? 'stale' : 'deployed';
}

/** Client-side hint mirroring the API rule; the API stays the authority. */
export function nameProblem(kind: Kind, fqname: string): string | null {
  const n = fqname.trim().toLowerCase();
  if (!n) return 'Name is required';
  if (kind === 'snippet') return /^[a-z0-9_][a-z0-9_.-]*$/.test(n) ? null : 'Use lowercase letters, digits, underscore, dot or dash';
  return /^[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+$/.test(n) ? null : 'Use catalog.schema.name (lowercase)';
}

export function routineCatalogWarning(kind: Kind, fqname: string): string | null {
  if (kind !== 'routine') return null;
  const cat = fqname.trim().toLowerCase().split('.')[0];
  return cat && !ROUTINE_CATALOGS.includes(cat) ? `Routines can only be deployed in the ${ROUTINE_CATALOGS.join('/')} catalog` : null;
}

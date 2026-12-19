import { CONTACT_FIELDS, type ContactField, type InventoryRow, type NodeKind, type Suggestion } from './types';

/** Page size used for every tree expansion request. */
export const CHILD_LIMIT = 1000;

export interface TreeNode {
  /** canonical fqn (lowercase, dot-joined) */
  id: string;
  kind: NodeKind;
  label: string;
  catalog: string;
  schema: string | null;
  table: string | null;
  dropped: boolean;
}

export interface ChildRequest {
  level: NodeKind;
  catalog: string;
  /** substring filter on fqn; children are re-checked client side */
  q?: string;
}

const lastPart = (fqn: string) => fqn.split('.').pop() ?? fqn;

export function nodeFromRow(r: InventoryRow): TreeNode {
  return {
    id: r.fqn,
    kind: r.level,
    label: lastPart(r.fqn),
    catalog: r.catalog,
    schema: r.schema_name || null,
    table: r.table_name || null,
    dropped: !!r.dropped,
  };
}

const byLabel = (a: TreeNode, b: TreeNode) => a.label.localeCompare(b.label);

/** Top of the tree: catalog rows only. */
export function rootNodes(rows: InventoryRow[]): TreeNode[] {
  return rows.filter((r) => r.level === 'catalog').map(nodeFromRow).sort(byLabel);
}

/** Which inventory queries fetch the children of a node. Leaves (columns) return []. */
export function childRequests(p: TreeNode): ChildRequest[] {
  switch (p.kind) {
    case 'catalog':
      return [{ level: 'schema', catalog: p.catalog }];
    case 'schema':
      return [
        { level: 'table', catalog: p.catalog, q: `${p.id}.` },
        { level: 'view', catalog: p.catalog, q: `${p.id}.` },
      ];
    case 'table':
    case 'view':
      return [{ level: 'column', catalog: p.catalog, q: `${p.id}.` }];
    default:
      return [];
  }
}

function belongs(p: TreeNode, r: InventoryRow): boolean {
  if (r.catalog !== p.catalog) return false;
  switch (p.kind) {
    case 'catalog':
      return r.level === 'schema';
    case 'schema':
      return (r.level === 'table' || r.level === 'view') && r.schema_name === p.schema;
    case 'table':
    case 'view':
      return r.level === 'column' && r.schema_name === p.schema && r.table_name === p.table;
    default:
      return false;
  }
}

/** Children of `p` among the rows returned for its child requests, de-duplicated and sorted. */
export function childNodes(p: TreeNode, rows: InventoryRow[]): TreeNode[] {
  const seen = new Set<string>();
  const out: TreeNode[] = [];
  for (const r of rows) {
    if (!belongs(p, r) || seen.has(r.fqn)) continue;
    seen.add(r.fqn);
    out.push(nodeFromRow(r));
  }
  return out.sort(byLabel);
}

/** Contact patch: only fields whose draft differs from the stored own value. Empty draft clears (null). */
export function contactPatch(
  own: Partial<Record<ContactField, string | null>> | undefined,
  draft: Record<ContactField, string>,
): Partial<Record<ContactField, string | null>> {
  const body: Partial<Record<ContactField, string | null>> = {};
  for (const f of CONTACT_FIELDS) {
    const next = (draft[f] ?? '').trim();
    const cur = own?.[f] ?? '';
    if (next === cur) continue;
    body[f] = next === '' ? null : next;
  }
  return body;
}

export function draftFromContacts(c: Partial<Record<ContactField, string | null>> | undefined): Record<ContactField, string> {
  const out = {} as Record<ContactField, string>;
  for (const f of CONTACT_FIELDS) out[f] = c?.[f] ?? '';
  return out;
}

export function isHttpUrl(v: string | null | undefined): boolean {
  if (!v) return false;
  return /^https?:\/\/\S+$/i.test(v.trim());
}

/** True when a value comes from an ancestor (or settings) rather than the object itself. */
export function isInherited(fqn: string, inheritedFrom: string | null | undefined): boolean {
  return !!inheritedFrom && inheritedFrom !== fqn;
}

export function distinctKeys(rows: { key: string }[]): string[] {
  return [...new Set(rows.map((r) => r.key))].sort();
}

export function sortByConfidence(items: Suggestion[]): Suggestion[] {
  return [...items].sort((a, b) => (b.confidence ?? -1) - (a.confidence ?? -1) || b.id - a.id);
}

export function pendingFor(fqn: string, items: Suggestion[]): Suggestion[] {
  return items.filter((s) => s.fqn === fqn);
}

export function distinctSources(items: Suggestion[]): string[] {
  return [...new Set(items.map((s) => s.source))].sort();
}

export function fmtConfidence(c: number | null | undefined): string {
  return c == null ? '\u2014' : `${Math.round(c * 100)}%`;
}

export interface DecisionSummary {
  decided: number;
  /** accepted but the value was not applied (a protected manual value exists) */
  notApplied: number;
  failed: number;
}

export function summarizeDecisions(results: PromiseSettledResult<{ applied?: boolean }>[]): DecisionSummary {
  const out: DecisionSummary = { decided: 0, notApplied: 0, failed: 0 };
  for (const r of results) {
    if (r.status === 'rejected') {
      out.failed += 1;
      continue;
    }
    out.decided += 1;
    if (r.value?.applied === false) out.notApplied += 1;
  }
  return out;
}

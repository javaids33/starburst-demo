import type { Group, Selector, SelectorDraft, StatusRow } from './api';
import { POLICIES } from './api';

/** A group in the editor: a Group plus a stable client key (new nodes have no id yet). */
export interface Node extends Omit<Group, 'children'> {
  key: string;
  children: Node[];
}

let seq = 0;
export const newKey = () => `n${++seq}`;

export function toNodes(groups: Group[]): Node[] {
  return groups.map((g) => ({ ...g, key: g.id != null ? `g${g.id}` : newKey(), children: toNodes(g.children ?? []) }));
}

export function toPayload(nodes: Node[]): Group[] {
  return nodes.map(({ key: _key, children, ...rest }) => ({ ...rest, children: toPayload(children) }));
}

export function blankNode(name = 'new_group'): Node {
  return {
    key: newKey(),
    name,
    soft_memory_limit: null,
    hard_concurrency_limit: 10,
    soft_concurrency_limit: null,
    max_queued: 100,
    scheduling_policy: null,
    scheduling_weight: null,
    jmx_export: null,
    soft_cpu_limit: null,
    hard_cpu_limit: null,
    children: [],
  };
}

export interface FlatRow {
  node: Node;
  depth: number;
  path: string;
}

export function flatten(nodes: Node[], depth = 0, prefix = ''): FlatRow[] {
  return nodes.flatMap((n) => {
    const path = prefix ? `${prefix}.${n.name}` : n.name;
    return [{ node: n, depth, path }, ...flatten(n.children, depth + 1, path)];
  });
}

export function updateNode(nodes: Node[], key: string, patch: Partial<Omit<Node, 'key' | 'children'>>): Node[] {
  return nodes.map((n) => (n.key === key ? { ...n, ...patch } : { ...n, children: updateNode(n.children, key, patch) }));
}

export function addChild(nodes: Node[], parentKey: string | null, child: Node): Node[] {
  if (parentKey === null) return [...nodes, child];
  return nodes.map((n) => (n.key === parentKey ? { ...n, children: [...n.children, child] } : { ...n, children: addChild(n.children, parentKey, child) }));
}

export function removeNode(nodes: Node[], key: string): Node[] {
  return nodes.filter((n) => n.key !== key).map((n) => ({ ...n, children: removeNode(n.children, key) }));
}

const MEM_RE = /^\d+(\.\d+)?(%|B|kB|MB|GB|TB|PB)$/;
const DUR_RE = /^\d+(\.\d+)?(ns|us|ms|s|m|h|d)$/;
const NAME_RE = /^[A-Za-z0-9_.${}-]+$/;

/** Problems in a whole tree (same rules as the API; the API stays authoritative). */
export function treeErrors(nodes: Node[]): string[] {
  const out: string[] = [];
  if (!nodes.length) out.push('at least one root group is required');
  const walk = (list: Node[], prefix: string) => {
    const seen = new Set<string>();
    for (const n of list) {
      const path = prefix ? `${prefix}.${n.name}` : n.name;
      if (!n.name || !NAME_RE.test(n.name)) out.push(`${path || '(unnamed)'}: invalid name`);
      if (seen.has(n.name)) out.push(`${path}: duplicate sibling name`);
      seen.add(n.name);
      if (n.soft_memory_limit && !MEM_RE.test(n.soft_memory_limit)) out.push(`${path}: soft memory must look like 30% or 10GB`);
      for (const k of ['soft_cpu_limit', 'hard_cpu_limit'] as const) {
        if (n[k] && !DUR_RE.test(n[k] as string)) out.push(`${path}: ${k} must be a duration such as 90s`);
      }
      if (!Number.isInteger(n.hard_concurrency_limit) || n.hard_concurrency_limit < 0) out.push(`${path}: hard concurrency must be a whole number >= 0`);
      if (!Number.isInteger(n.max_queued) || n.max_queued < 0) out.push(`${path}: max queued must be a whole number >= 0`);
      if (n.soft_concurrency_limit != null && n.soft_concurrency_limit > n.hard_concurrency_limit) out.push(`${path}: soft concurrency exceeds hard concurrency`);
      if (n.scheduling_policy && !(POLICIES as readonly string[]).includes(n.scheduling_policy)) out.push(`${path}: unknown scheduling policy`);
      walk(n.children, path);
    }
  };
  walk(nodes, '');
  return out;
}

export function parseTags(text: string): string[] {
  return Array.from(new Set(text.split(',').map((t) => t.trim()).filter(Boolean)));
}

export const EMPTY_SELECTOR: SelectorDraft = {
  group_id: 0,
  priority: 100,
  user_regex: null,
  source_regex: null,
  client_tags: [],
  query_type: null,
};

export function selectorErrors(d: SelectorDraft, leafIds: Set<number>): string[] {
  const out: string[] = [];
  if (!d.group_id) out.push('choose a target group');
  else if (!leafIds.has(d.group_id)) out.push('target must be a leaf group');
  if (!Number.isInteger(d.priority) || d.priority < 0) out.push('priority must be a whole number >= 0');
  for (const [label, rx] of [['user regex', d.user_regex], ['source regex', d.source_regex]] as const) {
    if (!rx) continue;
    try {
      new RegExp(rx.replace(/^\(\?i\)/, ''));
    } catch {
      out.push(`${label} is not a valid regex`);
    }
  }
  return out;
}

export function leafIds(nodes: Node[]): Set<number> {
  const ids = new Set<number>();
  const walk = (list: Node[]) => {
    for (const n of list) {
      if (n.children.length) walk(n.children);
      else if (n.id != null) ids.add(n.id);
    }
  };
  walk(nodes);
  return ids;
}

export function leafOptions(nodes: Node[]): { id: number; path: string }[] {
  return flatten(nodes)
    .filter((r) => !r.node.children.length && r.node.id != null)
    .map((r) => ({ id: r.node.id as number, path: r.path }));
}

export function statusByPath(rows: StatusRow[]): Record<string, StatusRow> {
  return Object.fromEntries(rows.map((r) => [r.path, r]));
}

export function selectorSummary(s: Selector): string {
  const parts: string[] = [];
  if (s.user_regex) parts.push(`user ~ ${s.user_regex}`);
  if (s.source_regex) parts.push(`source ~ ${s.source_regex}`);
  if (s.client_tags.length) parts.push(`tags ⊇ ${s.client_tags.join(',')}`);
  if (s.query_type) parts.push(`type = ${s.query_type}`);
  return parts.length ? parts.join(' and ') : 'any query';
}

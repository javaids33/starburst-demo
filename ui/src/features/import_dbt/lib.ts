import type { DagEdge, DagNode } from '../../shell/components/DagView';
import type { ImportOptions, PreviewResult } from './api';

/** 'a=b' lines -> override map. Returns the first bad line when one has no '=' or an empty side. */
export function parseOverrides(text: string): { map: Record<string, string>; error: string | null } {
  const map: Record<string, string> = {};
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const i = line.indexOf('=');
    const k = i > 0 ? line.slice(0, i).trim() : '';
    const v = i > 0 ? line.slice(i + 1).trim() : '';
    if (!k || !v) return { map, error: `Bad override line: ${line} (use source=catalog.schema)` };
    map[k] = v;
  }
  return { map, error: null };
}

export function buildOptions(f: { overrides: string; catalog: string; dag: string; team: string; tests: boolean }): {
  options: ImportOptions;
  error: string | null;
} {
  const { map, error } = parseOverrides(f.overrides);
  const options: ImportOptions = { include_tests: f.tests };
  if (Object.keys(map).length) options.overrides = map;
  if (f.catalog.trim()) options.default_catalog = f.catalog.trim();
  if (f.dag.trim()) options.dag_name = f.dag.trim();
  if (f.team.trim()) options.team = f.team.trim();
  return { options, error };
}

const KIND: Record<string, string> = { mv: 'managed MV', job: 'view job', check: 'check', inline: 'inline', seed: 'seed' };
export const actionLabel = (a: string) => KIND[a] ?? a;

export function dagGraph(p: PreviewResult): { nodes: DagNode[]; edges: DagEdge[] } {
  const byKey = new Map(p.nodes.map((n) => [n.key, n]));
  return {
    nodes: p.dag.nodes.map((n) => {
      const full = byKey.get(n.key);
      return {
        id: n.key,
        label: n.key,
        kind: actionLabel(n.action),
        badges: full?.severity === 'warn' ? ['warn'] : full?.best_effort ? ['best effort'] : undefined,
      };
    }),
    edges: p.dag.edges.map((e) => ({ source: e.from, target: e.to })),
  };
}

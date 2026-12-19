import { describe, expect, it } from 'vitest';
import type { Group } from '../api';
import { addChild, blankNode, flatten, leafIds, parseTags, removeNode, selectorErrors, EMPTY_SELECTOR, statusByPath, toNodes, toPayload, treeErrors, updateNode } from '../model';

const g = (id: number, name: string, children: Group[] = []): Group => ({
  id, name, soft_memory_limit: '30%', hard_concurrency_limit: 10, soft_concurrency_limit: null, max_queued: 100,
  scheduling_policy: 'fair', scheduling_weight: null, jmx_export: true, soft_cpu_limit: null, hard_cpu_limit: null, children,
});

describe('tree helpers', () => {
  const nodes = toNodes([g(1, 'adhoc'), g(2, 'dashboards', [g(3, 'heavy')])]);

  it('flattens with depth and dotted path', () => {
    expect(flatten(nodes).map((r) => [r.path, r.depth])).toEqual([['adhoc', 0], ['dashboards', 0], ['dashboards.heavy', 1]]);
  });

  it('adds, updates and removes nodes immutably', () => {
    const child = blankNode('x');
    const added = addChild(nodes, 'g1', child);
    expect(flatten(added).map((r) => r.path)).toContain('adhoc.x');
    expect(nodes[0].children).toHaveLength(0);
    const updated = updateNode(added, 'g3', { hard_concurrency_limit: 2 });
    expect(flatten(updated).find((r) => r.path === 'dashboards.heavy')?.node.hard_concurrency_limit).toBe(2);
    expect(flatten(removeNode(updated, 'g2')).map((r) => r.path)).toEqual(['adhoc', 'adhoc.x']);
  });

  it('payload drops client keys and keeps ids', () => {
    const p = toPayload(nodes);
    expect(p[1].children[0].id).toBe(3);
    expect(JSON.stringify(p)).not.toContain('"key"');
  });

  it('leafIds ignores parents and unsaved nodes', () => {
    expect([...leafIds(addChild(nodes, null, blankNode()))].sort()).toEqual([1, 3]);
  });
});

describe('validation', () => {
  it('accepts the seed tree', () => {
    expect(treeErrors(toNodes([g(1, 'adhoc')]))).toEqual([]);
  });
  it('reports problems', () => {
    const bad = toNodes([{ ...g(1, 'a'), soft_concurrency_limit: 20, soft_memory_limit: 'lots' }, g(2, 'a')]);
    const errs = treeErrors(bad);
    expect(errs.some((e) => e.includes('soft concurrency'))).toBe(true);
    expect(errs.some((e) => e.includes('soft memory'))).toBe(true);
    expect(errs.some((e) => e.includes('duplicate'))).toBe(true);
    expect(treeErrors([])).not.toEqual([]);
  });
  it('selector drafts', () => {
    const leaves = new Set([1]);
    expect(selectorErrors({ ...EMPTY_SELECTOR, group_id: 1 }, leaves)).toEqual([]);
    expect(selectorErrors({ ...EMPTY_SELECTOR, group_id: 2 }, leaves)).toContain('target must be a leaf group');
    expect(selectorErrors({ ...EMPTY_SELECTOR, group_id: 1, source_regex: '(' }, leaves)).toContain('source regex is not a valid regex');
    expect(selectorErrors({ ...EMPTY_SELECTOR, group_id: 1, source_regex: '(?i).*superset.*' }, leaves)).toEqual([]);
  });
});

describe('misc', () => {
  it('parses tags', () => expect(parseTags(' a, b ,,a')).toEqual(['a', 'b']));
  it('indexes status by path', () => {
    expect(statusByPath([{ path: 'adhoc', group_id: 1, running: 1, queued: 0, recent: 2 }]).adhoc.running).toBe(1);
  });
});

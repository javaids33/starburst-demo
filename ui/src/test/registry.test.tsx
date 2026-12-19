import { describe, expect, it, vi } from 'vitest';
import { buildNav, buildRegistry, topLevelCount, visibleModules } from '../shell/registry';
import { findCollisions } from '../shell/routes';
import { loadModules } from '../shell/registry';
import { mod } from './helpers';

const g = (m: unknown) => ({ default: m });

describe('registry', () => {
  it('skips invalid modules with a warning', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const r = buildRegistry({
      '../features/a/index.tsx': g(mod({ id: 'a' })),
      '../features/b/index.tsx': g({ id: 'b' }),
      '../features/c/index.tsx': g(mod({ id: 'c', section: 'Nope' as never })),
      '../features/d/index.tsx': {},
    });
    expect(r.map((m) => m.id)).toEqual(['a']);
    expect(warn).toHaveBeenCalledTimes(3);
  });

  it('a mocked foo feature appears in nav and parents nest', () => {
    const mods = buildRegistry({
      '../features/foo/index.tsx': g(mod({ id: 'foo', section: 'Admin' })),
      '../features/bar/index.tsx': g(mod({ id: 'bar', section: 'Admin', parent: 'foo' })),
    });
    const nav = buildNav(mods);
    expect(nav).toHaveLength(1);
    expect(nav[0].items.map((i) => i.module.id)).toEqual(['foo']);
    expect(nav[0].items[0].children.map((c) => c.id)).toEqual(['bar']);
  });

  it('sections are in fixed order', () => {
    const nav = buildNav([mod({ id: 'z', section: 'Admin' }), mod({ id: 'y', section: 'Query' }), mod({ id: 'x', section: 'Data' })]);
    expect(nav.map((s) => s.section)).toEqual(['Query', 'Data', 'Admin']);
  });

  it('welcome is hidden when another Query module exists', () => {
    const w = mod({ id: 'welcome', section: 'Query' });
    expect(visibleModules([w]).map((m) => m.id)).toEqual(['welcome']);
    expect(visibleModules([w, mod({ id: 'query', section: 'Query' })]).map((m) => m.id)).toEqual(['query']);
  });

  it('warns-able top-level count excludes children', () => {
    const mods = [mod({ id: 'p' }), mod({ id: 'c', parent: 'p' })];
    expect(topLevelCount(mods)).toBe(1);
  });
});

describe('routes collisions', () => {
  it('flags static vs param, wildcard and duplicates', () => {
    expect(findCollisions([{ id: 'a', path: 'data/:catalog/*' }, { id: 'b', path: 'data/iceberg' }])).toHaveLength(1);
    expect(findCollisions([{ id: 'a', path: 'data/:catalog' }, { id: 'b', path: 'data/iceberg' }])).toHaveLength(1);
    expect(findCollisions([{ id: 'a', path: 'x' }, { id: 'b', path: 'x' }])[0].reason).toBe('duplicate');
  });
  it('passes distinct routes', () => {
    expect(findCollisions([{ id: 'a', path: 'catalogs/*' }, { id: 'b', path: 'data/iceberg' }, { id: 'c', path: 'data/x/y' }])).toEqual([]);
  });
  it('real feature modules have no collisions and at most 25 top-level entries', () => {
    const mods = loadModules();
    expect(mods.length).toBeGreaterThan(0);
    expect(findCollisions(mods)).toEqual([]);
    expect(topLevelCount(mods)).toBeLessThanOrEqual(25);
  });
});

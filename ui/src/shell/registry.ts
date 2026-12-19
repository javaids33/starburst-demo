import { isValidElement } from 'react';
import { SECTIONS, type FeatureModule } from './types';

type GlobResult = Record<string, { default?: unknown }>;

export function validateModule(file: string, m: unknown): FeatureModule | null {
  const fail = (why: string) => {
    console.warn(`[registry] skipping ${file}: ${why}`);
    return null;
  };
  if (!m || typeof m !== 'object') return fail('no default export object');
  const x = m as Record<string, unknown>;
  if (typeof x.id !== 'string' || !x.id) return fail('missing id');
  if (typeof x.title !== 'string' || !x.title) return fail('missing title');
  if (!SECTIONS.includes(x.section as never)) return fail(`invalid section ${String(x.section)}`);
  if (typeof x.path !== 'string' || x.path.startsWith('/')) return fail('path must be a string without leading slash');
  if (x.icon == null) return fail('missing icon');
  if (!isValidElement(x.element)) return fail('element must be a React element');
  if (x.parent != null && typeof x.parent !== 'string') return fail('parent must be a string');
  return x as unknown as FeatureModule;
}

/** Validate a glob result; invalid or duplicate-id modules are warned about and skipped. */
export function buildRegistry(glob: GlobResult): FeatureModule[] {
  const seen = new Set<string>();
  const out: FeatureModule[] = [];
  for (const file of Object.keys(glob).sort()) {
    const def = glob[file]?.default;
    // Additive: one index.tsx may default-export an array when a feature owns pages under unrelated paths.
    for (const candidate of Array.isArray(def) ? def : [def]) {
      const m = validateModule(file, candidate);
      if (!m) continue;
      if (seen.has(m.id)) {
        console.warn(`[registry] skipping ${file}: duplicate id ${m.id}`);
        continue;
      }
      seen.add(m.id);
      out.push(m);
    }
  }
  return out;
}

export function loadModules(): FeatureModule[] {
  return buildRegistry(import.meta.glob('../features/*/index.tsx', { eager: true }) as GlobResult);
}

/** Welcome is a placeholder: hidden when another Query module exists. */
export function visibleModules(modules: FeatureModule[]): FeatureModule[] {
  const hasQuery = modules.some((m) => m.section === 'Query' && m.id !== 'welcome' && !m.hidden);
  return modules.filter((m) => !m.hidden && !(m.id === 'welcome' && hasQuery));
}

const byOrder = (a: FeatureModule, b: FeatureModule) =>
  (a.order ?? 100) - (b.order ?? 100) || a.title.localeCompare(b.title);

export interface NavNode {
  module: FeatureModule;
  children: FeatureModule[];
}

export function buildNav(modules: FeatureModule[]): { section: (typeof SECTIONS)[number]; items: NavNode[] }[] {
  const vis = visibleModules(modules);
  const ids = new Set(vis.map((m) => m.id));
  const top = vis.filter((m) => !m.parent || !ids.has(m.parent));
  return SECTIONS.map((section) => ({
    section,
    items: top
      .filter((m) => m.section === section)
      .sort(byOrder)
      .map((m) => ({ module: m, children: vis.filter((c) => c.parent === m.id).sort(byOrder) })),
  })).filter((s) => s.items.length > 0);
}

export const MAX_TOP_LEVEL = 25;

export function topLevelCount(modules: FeatureModule[]): number {
  return buildNav(modules).reduce((n, s) => n + s.items.length, 0);
}

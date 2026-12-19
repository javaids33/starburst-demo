import type { FeatureModule } from './types';

export interface Collision {
  a: string;
  b: string;
  reason: 'duplicate' | 'shadowed';
}

const seg = (p: string): string[] => p.replace(/^\/+|\/+$/g, '').split('/').filter(Boolean);
const isParam = (s: string) => s.startsWith(':');

/** Does route pattern `pattern` match the concrete static path `path`? */
function patternMatches(pattern: string[], path: string[]): boolean {
  for (let i = 0; i < pattern.length; i++) {
    const p = pattern[i];
    if (p === '*') return true;
    if (i >= path.length) return false;
    if (!isParam(p) && p !== path[i]) return false;
  }
  return pattern.length === path.length;
}

const isStatic = (s: string[]) => s.every((x) => !isParam(x) && x !== '*');

/**
 * A static path matched by another module's param/wildcard route (e.g. 'data/iceberg' vs
 * 'data/:catalog'), or duplicate paths, is a collision.
 */
export function findCollisions(modules: Pick<FeatureModule, 'id' | 'path'>[]): Collision[] {
  const out: Collision[] = [];
  for (let i = 0; i < modules.length; i++) {
    for (let j = i + 1; j < modules.length; j++) {
      const a = modules[i];
      const b = modules[j];
      const sa = seg(a.path);
      const sb = seg(b.path);
      if (sa.join('/') === sb.join('/')) {
        out.push({ a: `${a.id}:${a.path}`, b: `${b.id}:${b.path}`, reason: 'duplicate' });
        continue;
      }
      const staticA = isStatic(sa);
      const staticB = isStatic(sb);
      const aOverB = staticA && patternMatches(sb, sa);
      const bOverA = staticB && patternMatches(sa, sb);
      // A wildcard prefix also swallows deeper static paths: 'data/:c/*' covers 'data/iceberg'.
      const wild = (s: string[]) => s[s.length - 1] === '*';
      const aPrefix = staticA && wild(sb) && patternMatches(sb.slice(0, -1), sa);
      const bPrefix = staticB && wild(sa) && patternMatches(sa.slice(0, -1), sb);
      if (aOverB || bOverA || aPrefix || bPrefix) {
        out.push({ a: `${a.id}:${a.path}`, b: `${b.id}:${b.path}`, reason: 'shadowed' });
      }
    }
  }
  return out;
}

/** react-router path for a module ('/'-less in the contract). */
export const toRoutePath = (p: string) => '/' + p.replace(/^\/+/, '');
